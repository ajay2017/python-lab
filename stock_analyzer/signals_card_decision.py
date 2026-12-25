"""Gate module: what a 📡 Signals trim / bearish-signal card tells the owner today
(A4 C3a-ii, docs/plans/tuneup-sell.md "C3 build spec"; owner answers Q3 / Q4 2026-12-22).

📡 Signals no longer sizes a sale of its own. The app's one single-name sale is 🏠 Act Today's, so
each Signals trim or review card states a DECISION about today's sale of its name: the Act Today
sale it relays, or why there is none, or "no decision" when the check couldn't run. It never
carries a size, a share count, a dollar figure or a "Sell N shares" line, and it offers the
"📒 Sell per Act Today" button only when Act Today's cover sells the name.

First match wins:

  trim card    `single_name_decision.decide(..., surface="card")`: the same decision, from the same
               shared rule (`concentration_trim`), the 🔧 Tune-up / 🔗 Risk Analysis card states.
  review card  1  unread / stale     the Act Today read isn't for the current book (a refresh is
                                      offered)
               2  unchecked / view   the Act Today cover couldn't be built
               3  act_sells          Act Today exits (exit), risk-off trims (risk_off) or sells
                                      (sale) the name
               4  conditional        Act Today's trim of the name applies only if the company
                                      hasn't reported yet (report day), or it exits the name only
                                      if it closes below its stop ("watch the close"): no sell yet
               5  none / none        Act Today doesn't sell the name
  A trim card's watch-the-close case (no definite sale, a conditional stop exit) states the same
  "No sell yet" line; its report-day conditional is handled inside `single_name_decision.decide`.
  any other card type (the add card) has no sell decision: `decide` returns None (the add card
  keeps its own route to 📈 Analysis).

`sell_button` is `{"show", "shares"}`: shown only when the cover sells the name and the read is
current; `shares` is the cover's whole-share count, else the whole holding for a full exit, else
None (the owner types it). The button's caption is dropped: the decision text already says why
there is no button.

Pure (no streamlit, no I/O, no session state, no date logic; inputs are never mutated; never
raises) so app.py stays render-only. Every threshold in a text comes from `constants.py` through
the delegated modules. No `$`, `**` or share count in any produced text (🙈 Hide values masks
shares; the strings render unmasked).

  decide(act, cover, *, conditional=None, watch_close=None, unread=False) -> {"state","reason","text","hold_line",
                                                           "refresh","sell_button"} | None
  decide_read(act, read) -> the same dict | None: `decide` over the verified Act Today read; on a CHANGED book
                            (A6 C5) only the calls that still stand, else "No decision" (never "none")
"""
from __future__ import annotations

from stock_analyzer import (
    act_sell_cover,
    analysis_verdict_line,
    single_name_decision,
    stale_withhold,
)

_TYPES = ("trim", "review")


def _no_btn() -> dict:
    # Always a fresh dict: a caller may mutate its decision.
    return {"show": False, "shares": None}


def _error() -> dict:
    return {**single_name_decision.error_result(), "sell_button": _no_btn()}


def _button(t, cover, act) -> dict:
    # Built from the SAME cover entry the text read (`cover_for` is case-insensitive;
    # `sell_button` alone is not), so the text and the button can never disagree.
    entry = act_sell_cover.cover_for(cover, t) if isinstance(cover, dict) else None
    b = analysis_verdict_line.sell_button(
        t, {t: entry} if entry is not None else cover, held_shares=act.get("shares"))
    return {"show": b["show"], "shares": b["shares"]}


def _watch_close_text(t) -> str:
    return f"No sell yet: 🏠 Act Today exits {t} only if it closes below its stop."


def decide(act, cover, *, conditional=None, watch_close=None, unread=False) -> "dict | None":
    """The decision for one 📡 Signals trim / review card (see the module doc); None for any other
    card type or a non-dict `act`. `cover` = `act_sell_cover.view_sell_cover(view)` (None = the Act
    Today view couldn't be built); `conditional` = `act_sell_cover.conditional_trim_tickers(view)`;
    `watch_close` = `conditional_exit.conditional_tickers(view["active"])` (names Act Today exits
    only if they close below the stop); `unread` = the Act Today read isn't for the current book:
    "changed" / "unread" (A6 C10), read through `stale_withhold.withheld_reason` (a legacy truthy
    flag reads "changed"). Never raises: anything unexpected is the "couldn't run" decision with
    no button."""
    try:
        if not isinstance(act, dict) or act.get("type") not in _TYPES:
            return None
        t = str(act.get("ticker") or "").strip().upper()
        if not t:
            return _error()
        reason = stale_withhold.withheld_reason(unread)
        unread_now = reason is not None
        if (act.get("type") == "trim" and not unread_now and isinstance(cover, dict)
                and act_sell_cover.cover_for(cover, t) is None
                and single_name_decision._in_conditional(watch_close, t)):
            d = _watch_close_result(t)
        elif act.get("type") == "trim":
            d = single_name_decision.decide(
                t, act.get("weight"), act.get("shares"), cover,
                earnings_days=act.get("earnings_days"),
                n_positions=act.get("n_positions", 0),
                conditional=conditional, unread=unread, surface="card")
        else:
            d = _review(t, cover, reason, conditional, watch_close)
        btn = _no_btn() if unread_now else _button(t, cover, act)
        return {**d, "sell_button": btn}
    except Exception:  # noqa: BLE001 — a decision helper never raises into a render
        return _error()


def _watch_close_result(t) -> dict:
    return {"state": single_name_decision.STATE_CONDITIONAL, "reason": "watch_close",
            "text": _watch_close_text(t), "hold_line": None, "refresh": False}


def _review(t, cover, withheld, conditional=None, watch_close=None) -> dict:
    """The decision for a bearish-signal review card on `t` (first match; see the module doc).
    `withheld` = `stale_withhold.withheld_reason(unread)` ("changed" / "unread" / None)."""
    def res(state, reason, text, refresh=False):
        return {"state": state, "reason": reason, "text": text, "hold_line": None,
                "refresh": refresh}

    if withheld is not None:
        return res(single_name_decision.STATE_UNREAD, "stale",
                   stale_withhold.text(withheld, noun="sell"), refresh=True)
    if not isinstance(cover, dict):
        return res(single_name_decision.STATE_UNCHECKED, "view",
                   analysis_verdict_line._SELL_CHECK_UNREAD)
    entry = act_sell_cover.cover_for(cover, t)
    if entry is None:
        if single_name_decision._in_conditional(conditional, t):
            return res(single_name_decision.STATE_CONDITIONAL, "conditional",
                       f"No sell yet: 🏠 Act Today's trim of {t} applies only if the company "
                       f"hasn't reported yet.")
        if single_name_decision._in_conditional(watch_close, t):
            return _watch_close_result(t)
        return res(single_name_decision.STATE_NONE, "none",
                   analysis_verdict_line._NO_SELL_TODAY.format(t=t))
    if entry.get("exit") is True:
        return res(single_name_decision.STATE_ACT_SELLS, "exit",
                   f"Sell today: 🏠 Act Today exits {t}.")
    if entry.get("risk_off") is True:
        return res(single_name_decision.STATE_ACT_SELLS, "risk_off",
                   f"Sell today: 🏠 Act Today's risk-off trim of {t}.")
    return res(single_name_decision.STATE_ACT_SELLS, "sale",
               f"Sell today: the sale of {t} on 🏠 Act Today.")


def decide_read(act, read) -> "dict | None":
    """`decide` over the verified Act Today read (`_verified_act_today_read()`), A6 C5. None for a
    non-dict `act` or any card type but trim / review. Off a CHANGED book the inputs are HEAD's
    (`stale_withhold.relay_input`), so the decision is `decide`'s, byte for byte. On a CHANGED book
    (OQ4: never "none") only a sale that still stands is stated (a full exit; a kept partial sale
    as "at least this sale" with a rider; an untouched conditional call with a rider on the rest);
    anything else is the "No decision" card with a refresh offered and no sell button. A touched
    name never prefills the pre-trade held shares. Never raises."""
    try:
        if not isinstance(act, dict) or act.get("type") not in _TYPES:
            return None
        t = str(act.get("ticker") or "").strip().upper()
        scope = "book" if act.get("type") == "trim" else "name"
        ri = stale_withhold.relay_input(read, t, scope)
        if not ri["changed"]:
            return decide(act, ri["cover"], conditional=ri["conditional"],
                          watch_close=ri["watch_close"], unread=ri["unread"])
        a = act if ri["held_shares_ok"] else {**act, "shares": None}

        def _no_decision(txt) -> dict:
            return {"state": single_name_decision.STATE_UNREAD, "reason": "changed",
                    "text": txt, "hold_line": None, "refresh": True, "sell_button": _no_btn()}

        if ri["unread"]:
            return _no_decision(ri["text"])
        d = decide(a, ri["cover"], conditional=ri["conditional"],
                   watch_close=ri["watch_close"], unread=False)
        if d is None or d.get("state") not in (single_name_decision.STATE_ACT_SELLS,
                                               single_name_decision.STATE_CONDITIONAL):
            return _no_decision(stale_withhold.text("changed", ticker=t or None))
        return {**d, "hold_line": ri["rider"], "refresh": ri["rider"] is not None}
    except Exception:  # noqa: BLE001 — a decision helper never raises into a render
        return _error()

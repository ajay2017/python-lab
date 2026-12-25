"""Gate module: what a page that lists HELD names with a score or a signal states about selling
one of them today (PerfDiagSellZoneEitherOr C1, docs/plans/perf-diag-sell-relay.md; owner
2026-12-24: OQ1 relay only, NQ1 a breached stop states the exit, NQ2 decision first).

The app's one single-name sale is 🏠 Act Today's. 📊 Performance Diagnostics used to carry sale
advice of its own, keyed on a score band and an alpha band ("Trim 40-50% immediately", "Exit or
reduce"), which contradicted every rule that really owns a sale. This module is the one decision
the page may state per held name, RELAYED from 🏠 Act Today and never decided here:

    decide(read, ticker, signal, *, breached=None, breach_caption=None, breach_timing=None)
        -> {"state", "text", "refresh"}

`read` is the verified Act Today read (`_verified_act_today_read()`); `signal` is the name's
composite Signal text (the Sell-signal and withheld-score overlays read it); `breached` /
`breach_caption` / `breach_timing` are the page's live stop-breach inputs
(`buy_decision.stop_breached`, `held_stop_view.held_exit_stop_caption`, and
`stop_breach_timing.decide_for_row(row, now, stop=...)` read at the SAME clock as the caption).

`state`:
  sells         Act Today sells the name today (an exit, a risk-off trim or another sale), or the
                held stop is breached now (A1)
  conditional   a sale that applies only if the company hasn't reported yet (report day), or an
                exit only if the name closes below its stop ("watch the close")
  no_decision   the check could not run: the read is unread / offline / on a changed book, the
                Act Today view could not be built, the score is withheld, or a Sell-signal name
                has no decided outcome
  no_sell       Act Today doesn't sell the name

Base: `signals_card_decision.decide_read({"type": "review", ...}, read)` (A6: CURRENT / CHANGED /
UNREAD / OFFLINE books; an exit, a risk-off trim or another sale; watch the close; "doesn't sell").
On a CHANGED book its rider (`hold_line`) is appended. The overlays, in order:

  1. report-day conditional (base conditional, reason "conditional"): `report_day_conditional_text`
     replaces the base "No sell yet: ... trim ..." sentence, which is wrong for a Strong Sell
     conditional sell-all. (`signals_card_decision._review` may adopt the same function.)
  2. withheld composite score (`portfolio.WITHHELD_SIGNAL`), only on the "none" state: no
     Sell-signal call exists. Another rule's sale still wins (the base catches it first).
  3. Sell-signal name (`sell_card_owner.is_sell_signal`), only on the "none" state, read from the
     Brief's `sell_signal_outcomes` (`util.get_or_offline`): None = couldn't be read; no entry =
     "couldn't be decided today" (a Sell name whose breach recovered has no entry: it fails
     closed, never "No sell today"); done / done_unknown = `sell_signal_trim`'s own relay text;
     subshare; unread count; a sale with no card; else the fallback line.
  4. everything else: the base "No sell today" line.
  5. A1, last: any result that is not a sale, while `breached is True`, is the breach line
     (the caption only when it starts with "⛔", else `analysis_verdict_line.BREACHED_DEFAULT`,
     the `held_hold_box` rule). Act Today's cover reads only its own active list, so a stop that
     breached after Home's build is invisible to it. The state follows the breach's timing, the
     same one the caption words: `conditional` when `breach_timing["when"]` is WATCH_CLOSE or
     CHECK_CLOSE (the exit only if the name closes below its stop), else `sells` (SELL_NOW,
     TODAY_OPEN, NEXT_OPEN, NO_CLOCK, or no / invalid timing: the caption's own fallback is
     "sell at the next open"). A base that is already Act Today's watch-the-close conditional is
     never overridden (it is the same stop, already stated). The base's `refresh` and its
     CHANGED-book rider are kept on the override.

Pure (no streamlit, no I/O, no clock, no threshold, no session state; inputs never mutated; never
raises). No `$`, `**` or share count in any produced text except the breach line's own price
(the caption the 🥧 drill-down states). No "Hold the rest" (F-370).
"""
from __future__ import annotations

from stock_analyzer import (
    analysis_verdict_line,
    sell_card_owner,
    sell_signal_trim,
    signals_card_decision,
    single_name_decision,
    stop_breach_timing,
)
from stock_analyzer.util import get_or_offline

SELLS = "sells"
CONDITIONAL = "conditional"
NO_DECISION = "no_decision"
NO_SELL = "no_sell"

# What every fail-closed path says (a missing read, a garbage input, an exception).
COULDNT_RUN_TEXT = analysis_verdict_line._SELL_CHECK_UNREAD


def _out(state, text, refresh=False) -> dict:
    return {"state": state, "text": text, "refresh": bool(refresh)}


def no_decision_result() -> dict:
    """The fail-closed decision: "No sell decision — the sell check couldn't run." (a fresh dict)."""
    return _out(NO_DECISION, COULDNT_RUN_TEXT)


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def report_day_conditional_text(ticker) -> str:
    """The sentence for a report-day conditional sale (Act Today's trim or sell-all of the name
    applies only if the company hasn't reported yet). One source: 📊 Diagnostics uses it now and
    `signals_card_decision._review` can adopt it. No `$`, `**` or share count."""
    t = _norm(ticker)
    return (f"If {t} hasn't reported yet, make the sale on its 🏠 Act Today card before the "
            f"report; once it has reported, that sale no longer applies.")


def _is_withheld(signal) -> bool:
    try:
        from stock_analyzer.portfolio import WITHHELD_SIGNAL
        return signal == WITHHELD_SIGNAL
    except Exception:  # noqa: BLE001
        return "Withheld" in str(signal)


def _sell_signal_overlay(read, t) -> dict:
    """The decision for a Sell-signal name Act Today does not sell (the base's "none" state)."""
    brief = read.get("brief") if isinstance(read, dict) else None
    outcomes = get_or_offline(brief if isinstance(brief, dict) else None, "sell_signal_outcomes")
    if outcomes is None or not isinstance(outcomes, dict):
        return _out(NO_DECISION, f"No decision on {t}'s Sell signal: 🏠 Act Today's Sell-signal "
                                 f"call couldn't be read.")
    o = outcomes.get(t)
    if not isinstance(o, dict):
        return _out(NO_DECISION, f"No decision on {t}'s Sell signal: it couldn't be decided today.")
    mode = o.get("mode")
    if mode in (sell_signal_trim.MODE_DONE, sell_signal_trim.MODE_DONE_UNKNOWN):
        return _out(NO_SELL, sell_signal_trim._outcome_relay(t, o)["text"])
    if mode == sell_signal_trim.MODE_SUBSHARE:
        return _out(NO_SELL, f"No Sell-signal trim on {t}: its trim is under one whole share, "
                             f"so it holds.")
    if mode == sell_signal_trim.MODE_UNREAD and isinstance(o.get("line"), str) and o["line"]:
        return _out(NO_DECISION, o["line"])
    if (mode in (sell_signal_trim.MODE_EXIT, sell_signal_trim.MODE_TRIM, sell_signal_trim.MODE_REST)
            and o.get("card") is None):
        return _out(NO_DECISION, sell_signal_trim.nocard_line(t))
    return _out(NO_DECISION, f"No decision on {t}'s Sell signal: it couldn't be decided today.")


def _breach_text(breach_caption) -> str:
    cap = breach_caption.replace("\\$", "$") if isinstance(breach_caption, str) else ""
    if cap.startswith("⛔"):
        return cap.strip()
    return analysis_verdict_line.BREACHED_DEFAULT


def _decide(read, ticker, signal, breached, breach_caption, breach_timing) -> dict:
    t = _norm(ticker)
    if not t:
        return no_decision_result()
    base = signals_card_decision.decide_read({"type": "review", "ticker": t}, read)
    if not isinstance(base, dict):
        return no_decision_result()
    st = base.get("state")
    reason = base.get("reason")
    text = base.get("text")
    refresh = base.get("refresh") is True
    rider = base.get("hold_line")
    if not isinstance(text, str) or not text:
        return no_decision_result()
    if isinstance(rider, str) and rider:
        # A CHANGED book's rider ("At least this sale; the rest of today's call: No decision.").
        rider_tail = " " + rider
    else:
        rider_tail = ""

    if st == single_name_decision.STATE_ACT_SELLS:
        res = _out(SELLS, text + rider_tail, refresh)
    elif st == single_name_decision.STATE_CONDITIONAL:
        if reason == "watch_close":
            res = _out(CONDITIONAL, text + rider_tail, refresh)
        else:
            res = _out(CONDITIONAL, report_day_conditional_text(t) + rider_tail, refresh)
    elif st == single_name_decision.STATE_NONE:
        if _is_withheld(signal):
            res = _out(NO_DECISION, f"No decision on {t}: its composite score is withheld, so "
                                    f"🏠 Act Today makes no Sell-signal call on it.")
        elif sell_card_owner.is_sell_signal(signal):
            res = _sell_signal_overlay(read, t)
        else:
            res = _out(NO_SELL, text)
    else:
        # unread / unchecked (or any state the review path never returns): no decision.
        res = _out(NO_DECISION, text + rider_tail, refresh)

    if breached is True and res["state"] != SELLS:
        if st == single_name_decision.STATE_CONDITIONAL and reason == "watch_close":
            return res                      # the same stop, already stated by Act Today
        when = breach_timing.get("when") if isinstance(breach_timing, dict) else None
        state = (CONDITIONAL if when in (stop_breach_timing.WATCH_CLOSE,
                                         stop_breach_timing.CHECK_CLOSE) else SELLS)
        return _out(state, _breach_text(breach_caption) + rider_tail, refresh)
    return res


def decide(read, ticker, signal, *, breached=None, breach_caption=None,
           breach_timing=None) -> dict:
    """The decision one held name's row states about selling today: {"state", "text", "refresh"}
    (see the module doc). Never raises: anything unexpected is the "couldn't run" decision."""
    try:
        return _decide(read, ticker, signal, breached, breach_caption, breach_timing)
    except Exception:  # noqa: BLE001 — a decision helper never raises into a render
        return no_decision_result()

"""The ONE decision line 📈 Analysis states under a ticker's verdict.

Batch 1b C1a (docs/plans/batch-1b-golden-rule-legs.md, owner Q1 = B). The verdict rationale
under the score is a description; the app's decision sits in one line beside it, and that line
is RELAYED from decisions the app already makes, never decided here:

* NOT held: the 🚪 entry decision (``buy_decision.research_view``: Buy today / held by a gate /
  not a buy / no decision), the same call 🏠 Research a Stock makes.
* Held, label Hold / Buy / Strong Buy: Grow Today's add call (``research_view`` again).
* Held, label Sell / Strong Sell: Act Today's sell state (``buy_decision.held_sell_line``): the
  name is sold today, its held stop is breached now, checked and not sold, or the check could
  not run.
* Held, ANY label, whose held stop is breached NOW (``held_sell["state"] == "breached"``): the
  exit, red (batch 1b C1b, BreachedHeldAddNoExitLine). A held Hold / Buy under a breached stop
  never reads as an add call or the trend hold.
* Withheld verdict: no line (the page's "🚫 Verdict withheld" banner is the statement there).

Batch 1b C1b adds the journal buttons' pure decisions (``sell_button``, ``add_button``,
``sell_signal_context``): a holder sell button is drawn only for a name Act Today sells, an add
button only for a name Grow Today calls an add on. They relay; they decide nothing of their own.

Pure: no streamlit, no I/O, no threshold (every value lives in the modules it relays from).
``decision_line`` never raises: any failure is the "No decision — the buy check couldn't run"
view, grey.
"""
from __future__ import annotations

import logging
import math

from stock_analyzer import act_sell_cover, budget_view, buy_decision, daily_budget, sell_trigger_prefill

_SELL_LABELS = ("Sell", "Strong Sell")
# The "Not an entry today" / "Not an add today" banners carry a reason body and a source line;
# every other view's body points at Research-only wording ("▶ Analyze"), so Analysis drops it.
_BANNER_BADGES = ("Not an entry today", "Not an add today")
_BREACHED_DEFAULT = "Your held stop is breached — exit per Act Today's stop rule."
BREACHED_DEFAULT = _BREACHED_DEFAULT   # the owner-confirmed fallback line, for a page that has no caption


_NO_SELL_TODAY = "No sell today — Act Today doesn't sell {t}."
_SELL_CHECK_UNREAD = "No sell decision — the sell check couldn't run."
_LOG_THE_SALE = "Log the sale from 📒 Trade Journal."


def _line(text, tone, body="", source=None) -> dict:
    return {"text": str(text), "tone": tone, "body": body or "", "source": source}


def _crash_line() -> dict:
    return _line(buy_decision._crash_view()["title"], "grey")


def _held_sell_line(held_sell, view, breach_caption) -> dict:
    """The line for a HELD Sell / Strong Sell from ``held_sell_line``'s state."""
    state = held_sell.get("state")
    if state == "sold":
        # Act Today's own sell line (the view's title), red: Act Today sells the name today.
        return _line(view["title"], "red")
    if state == "breached":
        cap = breach_caption.replace("\\$", "$") if isinstance(breach_caption, str) else ""
        return _line(cap.strip() or _BREACHED_DEFAULT, "red")
    line = held_sell.get("line")
    if state in ("not_sold", "unknown") and isinstance(line, str) and line:
        return _line(line, "grey")
    return _crash_line()


def decision_line(decision, *, view, held_sell, breach_caption) -> "dict | None":
    """``{"text", "tone", "body", "source"}`` for the one decision line, or None.

    ``decision`` is ``buy_decision.decide``'s dict; ``view`` is ``buy_decision.research_view``'s
    dict for the same ticker (built by the caller from the Analysis page's own plan);
    ``held_sell`` is ``buy_decision.held_sell_line``'s dict (read for a held Sell / Strong
    Sell, and for a breached stop on a held name of any label); ``breach_caption`` is ``held_stop_view.held_exit_stop_caption``'s text for that name
    (used for a breached stop; ``$`` escapes are dropped, the page escapes at render).
    ``tone`` is green / amber / grey / red. ``body`` / ``source`` are set only when the view is
    the "Not an entry today" / "Not an add today" banner (its reason and source line). None for
    a withheld verdict. Never raises."""
    try:
        if not isinstance(decision, dict):
            return _crash_line()
        if decision.get("basis") == "withheld":
            return None
        if not isinstance(view, dict):
            return _crash_line()
        title = view["title"]
        tone = view["tone"]
        if (decision.get("held") is True
                and decision.get("decide_crashed") is not True
                and decision.get("unpriced") is not True
                and decision.get("holdings_unknown") is not True):
            hs = held_sell if isinstance(held_sell, dict) else {}
            if decision.get("label") in _SELL_LABELS:
                return _held_sell_line(hs, view, breach_caption)
            # C1b step 12: a held Hold / Buy under a breached stop states the exit too (the
            # sold state keeps the view's own Act Today line; every other state is the view).
            if hs.get("state") == "breached":
                return _held_sell_line(hs, view, breach_caption)
        # EtfBuyBarSplit C2b: a fund's grey "Not a buy" / "No decision" from the entry hold
        # (by "entry_hold") carries the hold banner's own body (reason, "Also:", "Clears
        # when:"), never Research-only wording, so Analysis keeps it too.
        if view.get("badge") in _BANNER_BADGES or view.get("by") == "entry_hold":
            return _line(title, tone, view.get("body"), view.get("source"))
        return _line(title, tone)
    except Exception:
        logging.getLogger(__name__).exception("analysis_verdict_line.decision_line crashed")
        return _crash_line()


# ───────────────────── the journal buttons (batch 1b C1b) ──────────────────────────────
def _positive(v):
    """A finite positive non-bool number, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if math.isfinite(v) and v > 0 else None


def held_hold_box(breached, breach_caption) -> "str | None":
    """What 📈 Analysis's held Hold branch draws in place of the blue "Hold ... Exit immediately
    if price closes below stop" box (batch 1b C1c, HeldHoldBoxOnBreach): None unless the held
    stop is breached NOW (``breached is True``, ``buy_decision.stop_breached``), so the usual
    Hold box is drawn. When breached, the caption that states the same exit as the page's decision
    line, the way the Sell branch's Exit Plan caption does: ``breach_caption``
    (``held_stop_view.held_exit_stop_caption``) only when it is a non-empty string that starts
    with "⛔" (its breach line), else ``BREACHED_DEFAULT``. A caption that isn't the breach line
    ("📉 Your stop ...", which the caption's own gap test can return where the page's
    ``pd.isna`` test says breached) never replaces the Hold box. Never raises."""
    if breached is not True:
        return None
    if isinstance(breach_caption, str) and breach_caption.startswith("⛔"):
        return breach_caption
    return BREACHED_DEFAULT


def sell_button(ticker, cover, *, held_shares=None, breached=False, unread_text=None) -> dict:
    """``{"show", "shares", "caption"}``: whether a HELD name's "📒 Sell per Act Today" button is
    drawn. ``cover`` is the ``"cover"`` from ``stale_withhold.analysis_read`` / ``drill_sell``
    (CURRENT book: ``act_sell_cover.view_sell_cover`` of the verified read's view; CHANGED book: the
    cover of a sale that still stands, from ``stale_withhold.relay_input``) or 📡 Signals' per-card
    cover (``signals_card_decision._button``) (``{TICKER: {"exit", "shares"}}``; None = couldn't
    check). The button is Act Today's own call and nothing else:

    * the ticker is in ``cover`` -> show; ``shares`` is the cover's whole-share count, else the
      whole holding (``held_shares``) when the entry is a full exit, else None (the owner types
      it). ``caption`` None.
    * not in ``cover`` -> no button; "No sell today — Act Today doesn't sell T."
    * ``cover`` None (or not a dict) -> no button; "No sell decision — the sell check couldn't
      run." (A6 C6: ``unread_text``, when a non-empty str, replaces this caption: the
      "No decision on T: ..." sentence ``stale_withhold.drill_sell`` states after a trade, so the
      page names the book change, not a failed check. A kwarg, not a ``stale_withhold`` wrapper,
      so this module never imports it.)
    * ``breached`` True (the held stop is breached NOW, ``buy_decision.stop_breached``) and no
      button -> the caption is only "Log the sale from 📒 Trade Journal." (owner Q3 2026-12-21: no
      button unless Act Today sells; the page's exit line / ⛔ caption is the call). ``unread_text``
      never replaces it (OQ4).

    Never raises (a bad input is the "couldn't run" caption)."""
    try:
        t = str(ticker).strip().upper()
        if not t or ticker is None:
            raise ValueError("no ticker")
        unread = unread_text if isinstance(unread_text, str) and unread_text else _SELL_CHECK_UNREAD
        no_sell = _NO_SELL_TODAY.format(t=t)
        if breached is True:
            unread = no_sell = _LOG_THE_SALE
        if not isinstance(cover, dict):
            return {"show": False, "shares": None, "caption": unread}
        if t not in cover:
            return {"show": False, "shares": None, "caption": no_sell}
        entry = cover[t] if isinstance(cover[t], dict) else {}
        shares = act_sell_cover.valid_shares(entry.get("shares"))
        if shares is None and entry.get("exit") is True:
            shares = _positive(held_shares)
        return {"show": True, "shares": shares, "caption": None}
    except Exception:
        return {"show": False, "shares": None,
                "caption": _LOG_THE_SALE if breached is True else _SELL_CHECK_UNREAD}


def sell_signal_context(ticker, today_et, reduce_calls, reduce_fresh) -> str:
    """The ``signal_context`` a "Sell per Act Today" button stages: the app's own reduce call
    on the name (``sell_trigger_prefill.default_for_sell``, the text the Trade Journal itself
    pre-fills for a SELL dated today), else the Brief-trim label Act Today's trim button writes.
    Never raises."""
    try:
        hit = sell_trigger_prefill.default_for_sell(
            ticker, today_et, today_et, reduce_calls, reduce_fresh)
        return hit or sell_trigger_prefill.BRIEF_TRIM_LABEL
    except Exception:
        return sell_trigger_prefill.BRIEF_TRIM_LABEL


def add_button(ticker, held_add, act_sold, *, breached=False, sized=None, button=True,
               unread_text=None) -> dict:
    """``{"show", "shares", "caption"}``: whether a HELD name's "📒 Add" button is drawn.
    ``held_add`` is ``sizing_path.held_add_verdict``'s dict (Grow Today's add call for the name;
    ``buy_decision.held_add_for`` builds it); ``act_sold`` whether Act Today sells the name today
    (True / False; anything else = the sell check couldn't run, which hides the button).
    Checked in this order, the first that applies wins; each hidden button's ``caption`` says why,
    in the "📒 Add button hidden — ..." wording 📈 Analysis uses:

    * ``breached`` True (the held stop is breached NOW, ``buy_decision.stop_breached``): hidden,
      "the stop is breached", the same call ``research_view`` makes ("No add today — the stop is
      breached"). Protect capital first: no add beside a breached stop, whatever Grow Today says.
    * ``act_sold`` True: hidden, Act Today sells the name today; not False: hidden, the sell check
      couldn't run. A6 C6: with a non-empty str ``unread_text`` (the "No add decision: ..." sentence
      ``stale_withhold.drill_sell`` states after a trade) that last leg is hidden with exactly that
      caption (no "📒 Add button hidden —" prefix); the breached and act-sold legs come first and
      keep their own captions.
    * state "paused" / "not_called" / anything else: hidden (not calling / isn't available).
    * state "add": shown only when the add has a size and ``button`` is True. ``sized`` None reads
      the size off the verdict's own Grow Today item (whole shares: ``shares``), the drill-down's
      case; a bool is the caller's own sizing (📈 Analysis's plan: ``bool(ps)``), and ``shares``
      is still the verdict's. No size: "no add size today"; ``button`` False (a Hold's Trade Plan
      has no button of its own): "the size is on its Grow Today card on Home".

    Never raises."""
    try:
        t = str(ticker).strip().upper()
        if ticker is None or not t:
            raise ValueError("no ticker")

        def _hidden(why):
            return {"show": False, "shares": None, "caption": f"📒 Add button hidden — {why}"}

        if breached is True:
            return _hidden("the stop is breached.")
        if act_sold is True:
            return _hidden(f"Act Today sells {t} today.")
        if act_sold is not False:
            if isinstance(unread_text, str) and unread_text:
                return {"show": False, "shares": None, "caption": unread_text}
            return _hidden("today's Act Today sell check couldn't run.")
        state = held_add.get("state") if isinstance(held_add, dict) else None
        if state == "add":
            item = held_add.get("item")
            sizing = item.get("sizing") if isinstance(item, dict) else None
            shares = (act_sell_cover.valid_shares(sizing.get("shares"))
                      if isinstance(sizing, dict) else None)
            if not button:
                return _hidden("the size is on its 🏠 Grow Today card on Home.")
            if sized is None:
                if shares is None:
                    return _hidden(f"Grow Today has no add size for {t} today.")
            elif sized is not True:
                return _hidden("no add size today (see above).")
            return {"show": True, "shares": shares, "caption": None}
        if state in ("paused", "not_called"):
            return _hidden(f"Grow Today isn't calling an add on {t} today.")
        return _hidden(f"Grow Today's add call for {t} isn't available.")
    except Exception:
        return {"show": False, "shares": None,
                "caption": "📒 Add button hidden — Grow Today's add call isn't available."}


_ADD_BUDGET_UNREAD = "No add decision: today's budget couldn't be checked — open 🏠 Home to rebuild it."
_ADD_BUDGET_NO_ROW = ("No add decision: today's Grow Today budget has no size for it — open 🏠 Home to "
                      "rebuild today's budget.")


def budgeted_add_button(ticker, button, held_add, cache, today) -> dict:
    """``add_button``'s dict with the Add prefill taken from TODAY'S BUDGET (AddPrefillRawSize).

    ``button`` is ``add_button``'s result. A hidden button is returned unchanged. A shown one
    carries the raw memo Brief's size (``held_add["item"]["sizing"]``, budget-free); that count
    is never the prefill. The shares come from Home's published budget (``cache`` =
    ``_new_position_budget_cache``): ``budget_view.grow_list_known(cache, today)`` must hold, and
    the count is ``daily_budget.apply_to_sizing(raw sizing, cache["per_ticker"][TICKER])["shares"]``
    (sized / partial / reserved: that count). No usable count (exhausted, called, released, a
    sector / group room hold): the button is hidden and the caption is "No add today: " plus the Grow
    card's own ``budget_view.unsized_reason``. No entry for the ticker: hidden, ``_ADD_BUDGET_NO_ROW``.
    A budget that is not known for today (None, another day, no Grow list): hidden,
    ``_ADD_BUDGET_UNREAD``.
    Never raises (a failure reads as the unread budget)."""
    if not isinstance(button, dict) or button.get("show") is not True:
        return button
    unread = {"show": False, "shares": None, "caption": _ADD_BUDGET_UNREAD}
    try:
        if not budget_view.grow_list_known(cache, today):
            return unread
        t = str(ticker).strip().upper()
        per = {str(k).upper(): v for k, v in cache["per_ticker"].items()}
        entry = per.get(t)
        item = held_add.get("item") if isinstance(held_add, dict) else None
        raw = item.get("sizing") if isinstance(item, dict) else None
        if not isinstance(entry, dict) or not isinstance(raw, dict):
            return {"show": False, "shares": None, "caption": _ADD_BUDGET_NO_ROW}
        sized = daily_budget.apply_to_sizing(raw, entry)
        shares = act_sell_cover.valid_shares(sized.get("shares"))
        if shares is not None:
            return {"show": True, "shares": shares, "caption": None}
        why = budget_view.unsized_reason(sized, cache.get("state") == "called")
        return {"show": False, "shares": None, "caption": f"No add today: {why}."}
    except Exception:
        return unread


# ───────────────────── the Buy-tab stop tile (A6 C7b, BuyTabStopLabelHeld) ──────────────
def stop_tile(bundle_stop, held_stop, *, held, add_offered) -> dict:
    """``{"label", "value", "tip"}``: the Stop tile on 📈 Analysis's Buy tab (and the Price
    Scenarios line, which reads the same value). A name that isn't held: "Stop Loss", the
    bundle's ATR stop (``bundle_stop``). A HELD name whose add is offered (``add_offered`` is
    True): "Stop for a new add", the bundle's ATR stop, since the add is a fresh entry. A HELD
    name otherwise: "Stop on your shares", ``held_stop`` (``held_stop_view.display_stop``; never
    the entry stop, so a held name with no held stop reads None). ``value`` is a finite positive
    number or None. Labels carry no count. Never raises (an exception reads the held / not-held
    label with no value; an unreadable ``held`` reads the not-held label with no value)."""
    try:
        is_held = bool(held)
    except Exception:
        # held unreadable: the not-held label, never a stop value
        return {"label": "Stop Loss", "value": None, "tip": "ATR Stop"}
    try:
        if not is_held:
            return {"label": "Stop Loss", "value": _positive(bundle_stop), "tip": "ATR Stop"}
        if add_offered is True:
            return {"label": "Stop for a new add", "value": _positive(bundle_stop),
                    "tip": "ATR Stop"}
        return {"label": "Stop on your shares", "value": _positive(held_stop),
                "tip": "Protective Stop"}
    except Exception:
        return {"label": "Stop on your shares" if is_held else "Stop Loss", "value": None,
                "tip": "Protective Stop" if is_held else "ATR Stop"}


def strip_caption(view, line, withheld_line) -> "str | None":
    """The caption 📈 Analysis's decision strip draws under its line while a sale is withheld
    (A6 C7b): ``view["caption"]`` (the ``research_view`` caption, e.g. "No sell decision: ..."),
    only when ``withheld_line`` is a non-empty str, ``view`` is a dict whose "caption" is a
    non-empty str, and ``line`` is a dict whose "text" equals the view's "title". The caption
    belongs to the view, so it shows only when the strip line IS the view's own line, never under
    a breach or sell line that ``decision_line`` put in its place. Otherwise None. Never raises."""
    try:
        if not (isinstance(withheld_line, str) and withheld_line):
            return None
        if not isinstance(view, dict) or not isinstance(line, dict):
            return None
        cap = view.get("caption")
        if not (isinstance(cap, str) and cap):
            return None
        return cap if str(line.get("text")) == str(view.get("title")) else None
    except Exception:
        return None

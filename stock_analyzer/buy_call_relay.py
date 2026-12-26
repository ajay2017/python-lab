"""The one assembly of the app's per-ticker buy / add call (batch 1b C3).

🏠 Research a Stock uses it now; the 🔍 Market Scanner (C3c) and 🔔 Catalyst Watch (C3d)
will, so the three never state different calls for one ticker. A surface that builds its own
book dict drops the group cap (`group_read`), so `compose` refuses one.

Pure: no streamlit import, no I/O. Every input is read by the caller (app.py) and passed in.
"""
from stock_analyzer import buy_decision

# What a surface says for a ticker it has no decide-grade bundle for (C3c / C3d render these).
NOT_ANALYSED_CALL = "No decision"
NOT_ANALYSED_WHY = "No decision — not analysed: ▶ Analyze it for today's call"


def bundle_for(ticker, held_data, grow_composites):
    """The decide-grade bundle for ``ticker`` (the full ``load_all`` shape: a dict with a
    ``rec`` or ``etf_rec`` dict), read from ``held_data`` first, then ``grow_composites``; None
    when neither source holds one. A Scanner "Load Signal Evidence" 1-month raw bundle is not a
    source: callers pass only ``_last_held_data`` / ``_grow_composites``. Never raises."""
    try:
        t = str(ticker or "").strip().upper()
        if not t:
            return None
        for src in (held_data, grow_composites):
            if not isinstance(src, dict):
                continue
            b = src.get(t)
            if isinstance(b, dict) and (isinstance(b.get("rec"), dict)
                                        or isinstance(b.get("etf_rec"), dict)):
                return b
        return None
    except Exception:
        return None


def compose(ticker, bundle, *, book, run, price_check, size_for, view_inputs_for, budget,
            today, now_et, epoch):
    """``{"decision", "inputs", "size", "vi", "view"}``: the app's buy / add call for one ticker,
    the exact composition 🏠 Research ran inline before batch 1b C3b.

    ``book`` is app.py ``_buy_book_inputs()``'s dict (it must carry ``group_read``, the group
    cap read: any other book drops the cap, so a book without the key raises ``ValueError``);
    ``run`` is ``_buy_check_run_ctx(...)``'s; ``price_check`` is
    ``price_dispute_hold.ticker_input``'s result for this ticker; ``size_for(decision)`` is the
    caller's fail-closed sizing callable (called once, only for a not-held decision that offers
    a size); ``view_inputs_for(decision)`` is app.py ``_decision_view_inputs``'s dict
    (``act_note``, ``sells_checked``, ``reduce_call``, ``stop_breached``, ``withheld_line``,
    ``withheld_caption``); ``budget`` is ``_new_position_budget_cache`` as published (None =
    couldn't be checked); ``today`` an ET date, ``now_et`` an aware ET datetime, ``epoch`` the
    coordination epoch. No try / except of its own: an exception reaches the caller."""
    if not isinstance(book, dict) or "group_read" not in book:
        raise ValueError(
            "buy_call_relay.compose needs app.py _buy_book_inputs()'s book "
            "(it carries the group cap read)")
    ti = buy_decision.ticker_inputs(ticker, bundle, book["pdf"])
    dec = buy_decision.decide(
        ticker=ticker, bundle=bundle, sctx=ti["sctx"], news_items=ti["news_items"],
        book=book, run=run, today=today, now_et=now_et, epoch=epoch,
        price_check=price_check)
    size = None
    if dec.get("held") is not True and dec.get("offer_size") is True:
        size = size_for(dec)
    vi = view_inputs_for(dec)
    view = buy_decision.research_view(
        dec, ticker=ticker, act_note=vi["act_note"],
        sells_checked=vi["sells_checked"], reduce_call=vi["reduce_call"],
        tone_state=run["tone_state"], home_state=run["home_state"],
        trend_state=run["trend_state"], built_at=book["built_at"],
        budget=budget, stop_breached=vi["stop_breached"], size=size,
        withheld_line=vi["withheld_line"], withheld_caption=vi["withheld_caption"],
        today=today)
    return {"decision": dec, "inputs": ti, "size": size, "vi": vi, "view": view}


def row_call(view):
    """``{"call", "why", "tone"}`` for a table row, from a ``research_view`` dict: its badge,
    title and tone. None, a non-dict or a view missing a key is the not-analysed row (grey).
    Never raises."""
    not_analysed = {"call": NOT_ANALYSED_CALL, "why": NOT_ANALYSED_WHY, "tone": "grey"}
    try:
        if not isinstance(view, dict):
            return not_analysed
        return {"call": view["badge"], "why": view["title"], "tone": view["tone"]}
    except Exception:
        return not_analysed

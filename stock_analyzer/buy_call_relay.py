"""The one assembly of the app's per-ticker buy / add call (batch 1b C3).

🏠 Research a Stock and the 🔍 Market Scanner (since C3c) use it; 🔔 Catalyst Watch (C3d)
will, so the three never state different calls for one ticker. A surface that builds its own
book dict drops the group cap (`group_read`), so `compose` refuses one.

Pure: no streamlit import, no I/O. Every input is read by the caller (app.py) and passed in.
"""
from datetime import datetime

from stock_analyzer import (
    asset_type, buy_check_state, buy_decision, earnings_date, entry_eligibility, market_time,
)
from stock_analyzer.constants import EARNINGS_URGENCY_SOON_DAYS, RELAY_BUNDLE_MAX_AGE_SEC

# What a surface says for a ticker it has no decide-grade bundle for (C3c / C3d render these).
NOT_ANALYSED_CALL = "No decision"
NOT_ANALYSED_WHY = "No decision — not analysed: ▶ Analyze it for today's call"
NOT_ANALYSED_CELL = "⚪ No decision"
# The dot a table cell leads with, by `research_view` tone (an unknown tone reads grey).
TONE_DOT = {"green": "🟢", "amber": "🟠", "grey": "⚪", "red": "🔴"}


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
    cap read, as a dict: any other book drops the cap, so a book without the key raises
    ``ValueError``; a None read is refused too, because ``apply_group`` treats None as "not
    wired" and fails open);
    ``run`` is ``_buy_check_run_ctx(...)``'s; ``price_check`` is
    ``price_dispute_hold.ticker_input``'s result for this ticker; ``size_for(decision)`` is the
    caller's fail-closed sizing callable (called once, only for a not-held decision that offers
    a size); ``view_inputs_for(decision)`` is app.py ``_decision_view_inputs``'s dict
    (``act_note``, ``sells_checked``, ``reduce_call``, ``stop_breached``, ``withheld_line``,
    ``withheld_caption``); ``budget`` is ``_new_position_budget_cache`` as published (None =
    couldn't be checked); ``today`` an ET date, ``now_et`` an aware ET datetime, ``epoch`` the
    coordination epoch. No try / except of its own: an exception reaches the caller."""
    if not isinstance(book, dict) or not isinstance(book.get("group_read"), dict):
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
    """``{"call", "why", "tone", "cell"}`` for a table row, from a ``research_view`` dict.
    ``call`` is its badge, ``tone`` its tone, ``cell`` the dot for that tone (``TONE_DOT``,
    unknown = grey) and the call. ``why`` is the title; a "Buy today" row appends the body
    (it carries "Share count: ▶ Analyze T (...)" and any "Not checked: ..." note), and a
    caption, when there is one, follows. None, a non-dict or a view missing a key is the
    not-analysed row (grey). Never raises."""
    not_analysed = {"call": NOT_ANALYSED_CALL, "why": NOT_ANALYSED_WHY, "tone": "grey",
                    "cell": NOT_ANALYSED_CELL}
    try:
        if not isinstance(view, dict):
            return not_analysed
        call, title, tone = view["badge"], view["title"], view["tone"]
        why = title
        body = view.get("body")
        if call == "Buy today" and isinstance(body, str) and body.strip():
            why = f"{title}. {body.strip()}"
        caption = view.get("caption")
        if isinstance(caption, str) and caption.strip():
            why = f"{why} {caption.strip()}"
        return {"call": call, "why": why, "tone": tone,
                "cell": f"{TONE_DOT.get(tone, '⚪')} {call}"}
    except Exception:
        return not_analysed


def crash_row() -> dict:
    """The row for a ticker whose call couldn't be built: ``row_call`` of
    ``buy_decision._crash_view()`` ("No decision", "No decision — the buy check couldn't run",
    grey). Never raises."""
    return row_call(buy_decision._crash_view())


def needs_price_check(ticker, bundle, held_set) -> bool:
    """Whether ``decide`` reads the price cross-check for this name: only a not-held Buy /
    Strong Buy with a real verdict (``entry_eligibility.analysis_needs_check``, the test
    ``decide`` itself applies). Any exception (a malformed bundle, no held set) is True: read
    it, the safe side. app.py ``_relay_buy_view`` fetches the cross-check only when this is
    True."""
    try:
        return bool(entry_eligibility.analysis_needs_check(
            *buy_decision.basis_label(bundle), str(ticker).strip().upper() in held_set))
    except Exception:
        return True


def _no_decision_row(why) -> dict:
    return {"call": NOT_ANALYSED_CALL, "why": why, "tone": "grey", "cell": NOT_ANALYSED_CELL}


def age_row(ticker, bundle, now_et) -> "dict | None":
    """None when ``bundle`` is fresh enough to state a call from, else a "No decision" row
    (call "No decision", grey, cell "⚪ No decision"). Batch 1b C3c, owner OQ1 = A: the bundle's
    ``fetched_at`` (an aware datetime, or an ISO string, "Z" accepted) must be at most
    ``RELAY_BUNDLE_MAX_AGE_SEC`` seconds before ``now_et`` (absolute instants; stale means
    strictly more). A stamp in the future is fresh, as 🏠 Home's own composite refresh treats it.
    A missing, unparseable or naive stamp, or a naive ``now_et``, reads "has no readable time".
    A stale row names when Home read it ("from 15:40 ET", or "from Fri Dec 18 15:40 ET" on
    another ET day than ``now_et``). Plain text. Never raises."""
    t = str(ticker or "").strip().upper()
    unreadable = _no_decision_row(
        f"No decision — 🏠 Home's analysis of {t} has no readable time; "
        "▶ Analyze for today's call")
    try:
        raw = bundle.get("fetched_at") if isinstance(bundle, dict) else None
        if isinstance(raw, datetime):
            fetched = raw
        elif isinstance(raw, str):
            fetched = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        else:
            return unreadable
        if (fetched.utcoffset() is None or not isinstance(now_et, datetime)
                or now_et.utcoffset() is None):
            return unreadable
        if (now_et - fetched).total_seconds() <= RELAY_BUNDLE_MAX_AGE_SEC:
            return None
        f = fetched.astimezone(market_time.ET)
        n = now_et.astimezone(market_time.ET)
        when = (f"{f:%H:%M} ET" if f.date() == n.date()
                else f"{f:%a %b} {f.day} {f:%H:%M} ET")
        return _no_decision_row(
            f"No decision — 🏠 Home's analysis of {t} is from {when}; "
            "▶ Analyze for today's call")
    except Exception:
        return unreadable


def _days_out(d) -> str:
    return f"{d} day{'s' if d != 1 else ''}"


def earnings_line(bundle, today, *, decision=None, held=None) -> "dict | None":
    """``{"text", "tone"}`` (tone "amber" for a hold, else "grey") for the earnings line under
    a relayed row, else None. The words and the hold edge come from
    ``entry_eligibility.check_earnings`` itself (this module hardcodes no day count): a name
    inside its hold window reads "No buy until the report is out (earnings in Nd)", one whose
    date couldn't be confirmed "No buy until the earnings date is confirmed: ...", a pass with a
    note "No earnings hold: ...", and a name with no date on file or a date that has passed a
    "No earnings decision: ..." line. A report beyond the hold window but within
    ``EARNINGS_URGENCY_SOON_DAYS`` is named "No earnings hold: the report is N days out.".

    None for: a non-dict / empty ``bundle``; an ETF; a stamped ``not_applicable`` read; and,
    when ``decision`` (``decide``'s dict) is given, a name whose call the earnings line must not
    second-guess: a crashed decision, a held name, anything that is not a not-held Buy / Strong
    Buy, a decision that is "holdings couldn't be checked" (``holdings_unknown``) or "unpriced"
    (an earnings line would be a second voice under that "No decision"), and a decision whose
    binding hold IS the earnings hold (the call already states it). ``held`` is the caller's
    own held flag for the row (app.py ``_relay_buy_views``'s ``"held"``): ``True`` returns None
    even with no ``decision`` (a stale or not-analysed row of a name you hold has no Buy
    decision, so no earnings line). With ``decision=None`` and a bundle that carries a ``rec`` /
    ``etf_rec`` (a stale or not-analysed row of 🏠 Home's analysis), only a Buy / Strong Buy
    gets a line; a Hold / Sell / withheld bundle returns None. A bundle with neither (the
    Scanner's evidence-only bundle) keeps the line. ``today`` an ET date. Never raises (None)."""
    try:
        if not isinstance(bundle, dict) or not bundle:
            return None
        if bundle.get("asset_type") == asset_type.ASSET_TYPE_ETF:
            return None
        res = earnings_date.raw_resolved(bundle)
        if isinstance(res, dict) and res.get("state") == earnings_date.STATE_NOT_APPLICABLE:
            return None
        if held is True:
            return None
        if isinstance(decision, dict):
            if decision.get("decide_crashed") is True or decision.get("held") is not False:
                return None
            if decision.get("holdings_unknown") is True or decision.get("unpriced") is True:
                return None
            if not entry_eligibility.analysis_needs_check(
                    decision.get("basis"), decision.get("label"), False):
                return None
            hold = decision.get("hold")
            if isinstance(hold, dict) and hold.get("check") in (
                    "earnings", buy_check_state.CHECK_EARNINGS_UNKNOWN):
                return None
        elif (isinstance(bundle.get("rec"), dict) or isinstance(bundle.get("etf_rec"), dict)):
            # No decision (a stale or not-analysed row) but Home's analysis carries a verdict:
            # only a not-held Buy / Strong Buy gets a line; a stale Hold / Sell bundle under
            # "No decision" would otherwise read "No earnings hold: ..." (an unread verdict).
            # A bundle with no verdict at all (the Scanner's evidence-only bundle) keeps its line.
            if not entry_eligibility.analysis_needs_check(*buy_decision.basis_label(bundle), False):
                return None
        raw = bundle.get("earnings")
        d = entry_eligibility._days_until(raw, today) if raw else None
        r = entry_eligibility.check_earnings({"earnings_days": d, "bundle": bundle})
        if isinstance(r, dict) and r.get("kind") == "hold":
            if r.get("check") == "earnings":
                return {"text": f"No buy until the report is out ({r['reason']})",
                        "tone": "amber"}
            if r.get("check") == buy_check_state.CHECK_EARNINGS_UNKNOWN:
                return {"text": ("No buy until the earnings date is confirmed: "
                                 f"{r['reason']}"), "tone": "amber"}
        if isinstance(r, dict) and r.get("kind") == "passed":
            note = str(r["detail"]).rstrip(".")
            if (isinstance(d, int) and not isinstance(d, bool)
                    and 0 <= d <= EARNINGS_URGENCY_SOON_DAYS):
                return {"text": f"No earnings hold: the report is {_days_out(d)} out ({note}).",
                        "tone": "grey"}
            return {"text": f"No earnings hold: {note}.", "tone": "grey"}
        if r is None:
            if d is None:
                return {"text": "No earnings decision: no earnings date on file",
                        "tone": "grey"}
            if d < 0:
                return {"text": ("No earnings decision: the earnings date on file has "
                                 "passed"), "tone": "grey"}
            if d <= EARNINGS_URGENCY_SOON_DAYS:
                return {"text": f"No earnings hold: the report is {_days_out(d)} out.",
                        "tone": "grey"}
        return None
    except Exception:
        return None

"""The shared buy ask (📈 Analysis + 🏠 Research a Stock) and Research's one-share gate.

Batch 1e C2 (docs/plans/rr-leg-and-room.md, owner Q5 = B). 🏠 Research used to say "Buy today"
for a not-held Buy whenever Home's budget cache was not spent, while 📈 Analysis sized the same
ticker through ``budget_view.plan_downstream`` (re-reading trades and emailed sizes, charging the
Watchlist's plan, one-share rule, remainder floor) and could give 0 shares. Now both pages build
the SAME ask (``ask_for``), run the SAME plan, and Research says "Buy today" only when that plan
gives the name at least one share (``research_gate``). The parity property: for a not-held Buy,
``buy_decision.research_view`` says "Buy today" iff Analysis's plan gives >= 1 share for the same
ticker and inputs.

``ask_for`` is the Analysis ask block MOVED, not changed. ``research_gate`` returns None when "Buy
today" stands, else a view dict shaped like ``buy_decision._view``. Pure: no streamlit, no I/O.
Every threshold lives in constants.py (imported here) or in the modules called. Imported BY
``buy_decision``; it must never import it back (a cycle). Never raises: ``ask_for`` degrades to a
"no reason" ask, ``research_gate`` to the "couldn't be checked" view.
"""
from __future__ import annotations

from stock_analyzer import budget_view as _budget_view
from stock_analyzer import cap_room as _cap_room
from stock_analyzer import daily_budget as _daily_budget
from stock_analyzer import page_sizing as _page_sizing
from stock_analyzer import risk as _risk
from stock_analyzer import sizing_path as _sizing_path
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    NET_CAPITAL_POSITION_CAP_PCT,
    RISK_PCT_PER_TRADE,
    SINGLE_NAME_CEILING,
)
from stock_analyzer.util import finite_or_none, get_or_offline, sizing_unavailable_caption

_UNCHECKED = "today's new-position budget couldn't be checked"
_BADGE_NO = "Not a buy today"


def ask_for(ticker, result, decision, *, held_set, portfolio_value, net_capital, pdf,
            holdings_state, last_held) -> dict:
    """The one budget ask for a ticker: ``{"held", "ps", "size_res", "ask", "no_size_reason"}``.

    Moved verbatim from the 📈 Analysis page. ``decision`` is ``buy_decision.decide``'s dict
    (only ``offer_size`` is read), ``result`` the ticker's bundle (``current_price`` /
    ``stop`` / ``total``). No size on offer: no ask (it can neither consume nor be counted in
    today's budget plan), ``held`` False. Otherwise ``held`` is whether the name is in
    ``held_set``: a held add is sized on the WHOLE position through the one shared sizing path
    (``size_res`` is that path's result, ``ps`` its sized ps with the book figures attached);
    a not-held Buy is F-255's ``position_sizing`` (``ps`` None when it cannot size, and then
    ``no_size_reason`` is ``risk.sizing_unavailable_reason``'s code, None if that raised). The
    ``ask`` is ``{"ticker", "composite", "price", "ps"}`` whenever a size is on offer, even with
    ``ps`` None."""
    out = {"held": False, "ps": None, "size_res": None, "ask": None,
           "no_size_reason": None}
    if not decision["offer_size"]:
        return out
    price = result["current_price"]
    stop = result["stop"]
    if str(ticker).strip().upper() in held_set:
        # S-D: a held add is sized on the WHOLE position (what is already held counts toward
        # both caps) through the one shared sizing path.
        res = (
            _sizing_path.size_position(
                entry=price, stop=stop, gross_book=portfolio_value,
                net_capital=net_capital,
                existing_value=_sizing_path.held_value(
                    ticker, pdf, holdings_state, held_tickers=last_held))
            if price and stop and price > stop else None
        )
        out["held"] = True
        out["size_res"] = res
        ps = (
            dict(res["ps"], portfolio_value=round(portfolio_value, 2),
                 net_capital=(round(net_capital, 2) if net_capital is not None else None))
            if res is not None and res["state"] == "sized" else None
        )
    else:
        ps = (
            _risk.position_sizing(
                portfolio_value, RISK_PCT_PER_TRADE, price, stop, SINGLE_NAME_CEILING,
                net_capital=net_capital, max_capital_pct=NET_CAPITAL_POSITION_CAP_PCT,
            )
            if price and stop and price > stop else None
        )
        if not _sized(ps):
            try:
                out["no_size_reason"] = _risk.sizing_unavailable_reason(
                    portfolio_value, price, stop, SINGLE_NAME_CEILING,
                    net_capital=net_capital, max_capital_pct=NET_CAPITAL_POSITION_CAP_PCT)
            except Exception:
                out["no_size_reason"] = None
    out["ps"] = ps
    out["ask"] = {"ticker": ticker, "composite": result.get("total"),
                  "price": price, "ps": ps}
    # ClusterWeightUncapped C5c: the stamps the post-trade sector / group rooms read
    # (`cap_room.meta_of`), each only when its source is present (an unstamped ask reads as
    # UNKNOWN downstream and is withheld, never sized past a cap).
    sctx = decision.get("sctx")
    if isinstance(sctx, dict):
        out["ask"]["sector"] = sctx.get("sector") if sctx.get("classified") else None
    if result.get("asset_type") == ASSET_TYPE_ETF:
        out["ask"]["sector_exempt"] = True
    if "group_room" in decision:
        gr = decision["group_room"]
        out["ask"]["group_room"] = dict(gr) if isinstance(gr, dict) else gr
    return out


def _sized(ps) -> bool:
    """A sizing dict with a finite share count of at least one (the plan's own test)."""
    if not isinstance(ps, dict):
        return False
    sh = finite_or_none(ps.get("shares"))
    return sh is not None and sh >= 1


def _view(badge, tone, title, body="") -> dict:
    return {"badge": badge, "tone": tone, "title": title, "body": body,
            "source": None, "caption": None}


def _unchecked() -> dict:
    return _view("No decision", "grey", "No decision — " + _UNCHECKED)


def f255_cause(reason, ticker, *, price, portfolio_value, net_capital) -> dict:
    """Why a not-held Buy's F-255 size is not a whole share, by ``reason`` (`ask_for`'s
    `no_size_reason`): ``{"tone", "why", "body"}``. ``why`` is the clause a view's title states after
    its badge (no leading badge, no trailing period); ``tone`` is "amber" for a firm hold (ceiling,
    net-capital cap) and "grey" for a check that couldn't run; ``body`` is the Analysis caption's text
    (ceiling, capital with net capital left), "Open 🏠 Home to load it." (portfolio), else "". The one
    source of these words for `_f255_view` and `watchlist_mirror.no_share_view`. Pure."""
    t = ticker

    def caption():
        return sizing_unavailable_caption(
            reason, price=price, portfolio_value=portfolio_value, net_capital=net_capital,
            single_ceiling_pct=SINGLE_NAME_CEILING,
            capital_cap_pct=NET_CAPITAL_POSITION_CAP_PCT)

    if reason == "ceiling":
        return {"tone": "amber",
                "why": f"one share of {t} is above the "
                       f"{int(SINGLE_NAME_CEILING)}% single-name ceiling for this account",
                "body": caption()}
    if reason == "capital":
        net = finite_or_none(net_capital)
        if net is not None and net > 0:
            return {"tone": "amber",
                    "why": f"one share of {t} is above the "
                           f"{int(NET_CAPITAL_POSITION_CAP_PCT)}% net-capital cap",
                    "body": caption()}
        return {"tone": "amber",
                "why": "there is no net capital left to size a new position against", "body": ""}
    if reason == "portfolio":
        return {"tone": "grey", "why": "your portfolio value isn't loaded this session",
                "body": "Open 🏠 Home to load it."}
    if reason == "stop":
        return {"tone": "grey",
                "why": "the stop is missing or at or above the price, so no position size can be set",
                "body": ""}
    return {"tone": "grey", "why": f"no position size could be worked out for {t}", "body": ""}


def _f255_view(ask, size, t):
    """The view for a not-held Buy whose F-255 size is not a whole share, by cause."""
    inner = ask.get("ask")
    c = f255_cause(ask.get("no_size_reason"), t,
                   price=inner.get("price") if isinstance(inner, dict) else None,
                   portfolio_value=size.get("portfolio_value"), net_capital=size.get("net_capital"))
    badge = _BADGE_NO if c["tone"] == "amber" else "No decision"
    return _view(badge, c["tone"], f"{badge} — {c['why']}", c["body"])


def research_gate(size, ticker) -> "dict | None":
    """None when "Buy today" stands for a not-held Buy, else the view that replaces it.

    ``size`` is ``{"ask": <ask_for output>, "plan": <budget_view.plan_downstream dict or None>,
    "portfolio_value", "net_capital"}``: Research's own sizing, the one 📈 Analysis runs. In
    order: no size / ask -> grey "couldn't be checked"; the F-255 size is under one share ->
    by cause (ceiling / net-capital cap: amber, with the Analysis caption's text as the body;
    no portfolio value / bad stop: grey); a row whose sector or group couldn't be read
    (`room_unread`, C5c) -> grey, naming which; no plan, an unknown plan or row -> grey; the plan's row
    sized (>= 1 share, a mirror included) -> None; otherwise amber "Not a buy today" with the
    reason ("today's room left is less than one share of T" when 0 < left < the ask's price,
    else the Grow Today card's own short reason, ``budget_view.unsized_reason``). Never raises:
    any failure is the grey "couldn't be checked" view."""
    try:
        t = str(ticker).strip().upper()
        if not isinstance(size, dict) or not isinstance(size.get("ask"), dict):
            return _unchecked()
        ask = size["ask"]
        if not _sized(ask.get("ps")):
            return _f255_view(ask, size, t)
        plan = size.get("plan")
        if not isinstance(plan, dict):
            return _unchecked()
        results = get_or_offline(plan, "results")
        row = results.get(t) if isinstance(results, dict) else None
        inner = ask.get("ask")
        return row_view(plan, row, t, inner.get("price") if isinstance(inner, dict) else None)
    except Exception:
        return _unchecked()


def _title(badge, note) -> str:
    """"badge — note", or the note alone when it already opens with the badge's words (a line such
    as "Not a buy today: ..." / "No decision on a size: ..." never reads twice)."""
    if note.startswith(badge) or (badge == "No decision" and note.startswith("No decision")):
        return note
    return f"{badge} — {note}"


def _page_row_view(row) -> "dict | None":
    """The view of a row `page_sizing.plan` wrote with a status of its own (C4a / C4b), or None for
    any other row. Read BEFORE `_sized(row["ps"])`: these rows carry no size, and one must never fall
    through to "Buy today". SESSION_HELD is grey (never "Buy today"); NOT_IN_DAY_LIST /
    HOME_WITHDRAWN / HOME_NO_SIZE are amber "Not a buy today" unless the row's own tone is grey;
    NO_DECISION is grey "No decision"."""
    status = row.get("status")
    note = row.get("note")
    note = note.strip() if isinstance(note, str) and note.strip() else ""
    if status == _page_sizing.SESSION_HELD:
        # one closed set of session badges (`page_sizing.session_hold`), as literals so the Scanner's
        # badge classifier can read them; anything else reads "No decision" (fail closed)
        _sb = row.get("badge")
        badge = ("Before the open" if _sb == "Before the open"
                 else "Market closed" if _sb == "Market closed" else "No decision")
        # the same headline form as `buy_decision._budget_gate`'s session view (`session_hold["title"]`)
        title = row.get("title")
        if not (isinstance(title, str) and title.strip()):
            title = f"{badge} — " + (note or "No decision on a size: the market clock couldn't be read.")
        return _view(badge, "grey", title)
    if status in (_page_sizing.NOT_IN_DAY_LIST, _page_sizing.HOME_WITHDRAWN,
                  _page_sizing.HOME_NO_SIZE):
        if row.get("tone") == "grey":
            return _view("No decision", "grey", _title("No decision", note or "no size"))
        return _view(_BADGE_NO, "amber", _title(_BADGE_NO, note or "no size"))
    if status == _page_sizing.NO_DECISION:
        return _view("No decision", "grey", _title("No decision", note or _UNCHECKED))
    return None


def row_view(plan, row, ticker, price, no_size_reason=None) -> "dict | None":
    """None when "Buy today" stands for `row` (the plan's own row for `ticker`), else the view that
    replaces it: the tail of `research_gate` (zero behaviour change), plus the rows `page_sizing.plan`
    gives a status of its own (`_page_row_view`, checked first). `price` is the ask's price (the
    "room left is less than one share" reason). `no_size_reason` is accepted for the 📋 Watchlist
    caller (C4c) and not read yet. Never raises: any failure is the grey "couldn't be checked" view."""
    try:
        t = str(ticker).strip().upper()
        if isinstance(row, dict):
            page_view = _page_row_view(row)
            if page_view is not None:
                return page_view
        ask = {"ask": {"price": price}}
        # ClusterWeightUncapped C5c: the plan could not measure the sector / group caps because the
        # holdings frame couldn't be read (or is stale): title it with the reason once, and say what clears it.
        if isinstance(row, dict) and row.get("rooms_frame") is True:
            return _view("No decision", "grey", "No decision — " + _budget_view.ROOMS_FRAME_WHY,
                         "It clears when 🏠 Home rebuilds your holdings.")
        # ClusterWeightUncapped C5c: a plan that ran but could not read this name's sector or group
        # says so (no "Buy today" on a size past a cap it couldn't measure), before the generic view.
        if (isinstance(row, dict) and row.get("room_unread") in (_cap_room.KIND_GROUP,
                                                                 _cap_room.KIND_SECTOR)
                and plan.get("state") != "unknown"):
            return _view("No decision", "grey",
                         "No decision — " + _cap_room.unknown_reason(row["room_unread"]),
                         _budget_view.room_unread_clear_line(row["room_unread"]))
        if (plan.get("state") == "unknown" or not isinstance(row, dict)
                or row.get("status") == _daily_budget.BUDGET_UNKNOWN):
            reason = plan.get("reason")
            tail = (f" ({reason})" if plan.get("state") == "unknown"
                    and isinstance(reason, str) and reason.strip() else "")
            note = row.get("note") if isinstance(row, dict) else None
            return _view("No decision", "grey", "No decision — " + _UNCHECKED + tail,
                         note if isinstance(note, str) and note.strip() else "")
        if _sized(row.get("ps")):
            return None
        note = row.get("note")
        return _view(_BADGE_NO, "amber", f"{_BADGE_NO} — " + _why(plan, row, ask, t),
                     note if isinstance(note, str) and note.strip() else "")
    except Exception:
        return _unchecked()


def _why(plan, row, ask, t) -> str:
    """The short reason a sized ask got no whole share from the plan."""
    exhausted_by = row.get("exhausted_by")
    called = plan.get("state") == "called"
    summary = plan.get("summary")
    left = finite_or_none(summary.get("left")) if isinstance(summary, dict) else None
    inner = ask.get("ask")
    price = finite_or_none(inner.get("price")) if isinstance(inner, dict) else None
    if (exhausted_by not in (_daily_budget.EXHAUSTED_BY_RELEASED,
                             _daily_budget.EXHAUSTED_BY_FLOOR,
                             _daily_budget.EXHAUSTED_BY_LEVERAGE,
                             _daily_budget.EXHAUSTED_BY_LEVERAGE_FLOOR,
                             *_daily_budget.ROOM_EXHAUSTED_BY)
            and not called and left is not None and price is not None
            and price > 0 and 0 < left < price):
        return f"today's room left is less than one share of {t}"
    try:
        entry = {"status": row.get("status"), "exhausted_by": exhausted_by,
                 "floor_shares": row.get("floor_shares"),
                 "uncapped_shares": row.get("uncapped_shares"),
                 "released_at": row.get("released_at"),
                 "leverage_max": row.get("leverage_max"), "cut_by": row.get("cut_by")}
        # ClusterWeightUncapped C5a: the post-trade room's own fields (a room hold names its bucket).
        for k in ("room_label", "room_cap", "room_at_cap", "room_merged", "room_worst", "room_used",
                  "room_holders"):
            if k in row:
                entry[k] = row[k]
        # The leverage limit's called state names itself on the plan's summary; the row
        # carries only the status (budget_view._exhausted_note reads it off the entry).
        if called and isinstance(summary, dict) and summary.get("called_by"):
            entry["called_by"] = summary.get("called_by")
        return _budget_view.unsized_reason(
            _daily_budget.apply_to_sizing({"ticker": t}, entry), called=called)
    except Exception:
        return _budget_view.unsized_reason({"budget_exhausted": True})

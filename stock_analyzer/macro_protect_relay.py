"""Gate module: what a 📅 Pre-Event Playbook position line says about a sale (Q8, owner
2026-12-30; spec c:/tmp/lane_c/dc_phase1/q8_protect_spec.md with its v1.1 FOLD).

The playbook sizes no sale of its own. Each position's line relays 🏠 Act Today's call on that
name (one voice per name), or states "No decision" when Act Today can't be read for today's
holdings. The playbook keeps its scenario analysis and its PROTECT / WATCH / HOLD /
OPPORTUNITY flags (a flag is a category, not a call).

  line(answer, action, *, released, producer_detail, ticker, view_active)
        -> {"detail", "state", "refresh"}
  relay_playbooks(playbooks, read) -> {"playbooks", "refresh"}

`answer` is `stale_withhold.name_sell(read, ticker)` (the one reader of the verified Act Today
read, so every book state is folded there). Per line, the first row that applies wins:

  released event            the producer's own released text (no relay)
  Act Today sells the name  the SALE relay (exit / N shares / part of it; a CHANGED book's
                            kept partial sale reads name_sell's own floor text), any action
  "none" and a conditional  the watch-the-close line, or the report-day line (the former wins),
  Act Today item on the     any action: a card that may sell at the next open is never "no sale"
  name
  "none"                    PROTECT: "has no sale"; WATCH / HOLD / OPPORTUNITY: the producer's
                            own detail
  withheld / unread         PROTECT, WATCH, HOLD: the house "No decision" text (refresh True);
                            OPPORTUNITY: the producer's detail (buy side, 📈 Analysis owns it)
  offline / any failure     PROTECT, WATCH, HOLD: `stale_withhold.text("offline", ticker=T)`;
                            OPPORTUNITY: the producer's detail

FAIL CLOSED: nothing here ever raises, and an unreadable Act Today never reads as "no sale" or
"Hold current position". The relay never says "today" (on a weekend Act Today's card says "at
the next open"). No `$`, `<`, `>` or `**` in any produced text; no number follows "sell"
unless Act Today sells the name. No threshold lives here (the flags come from `macro_playbook`).
"""
from __future__ import annotations

from stock_analyzer import act_sell_cover, conditional_exit, report_window, stale_withhold
from stock_analyzer.text_fmt import share_word
from stock_analyzer.trim_sizing import fmt_shares

_HOME_CARD = "see its card on 🏠 Home"
_NO_READ_ACTIONS = ("PROTECT", "WATCH", "HOLD")     # the lines this module owns when nothing can be read


def _norm(ticker) -> str:
    try:
        return str(ticker).strip().upper() if ticker is not None else ""
    except Exception:
        return ""


def _result(detail, state, refresh=None) -> dict:
    d = str(detail)
    return {"detail": d, "state": state,
            "refresh": (stale_withhold.tail("page") in d) if refresh is None else bool(refresh)}


def _fail_closed(action, producer_detail, t) -> dict:
    """The line when nothing can be read: PROTECT / WATCH / HOLD state "No decision"
    (offline text); OPPORTUNITY keeps the producer's buy-side pointer."""
    if action in _NO_READ_ACTIONS:
        return _result(stale_withhold.text("offline", ticker=t or None), "offline")
    return _result(producer_detail, "producer")


def _sale_text(t, entry) -> str:
    n = act_sell_cover.valid_shares(entry.get("shares")) if isinstance(entry, dict) else None
    if isinstance(entry, dict) and entry.get("exit") is True:
        return f"🏠 Act Today: sell all of {t}; {_HOME_CARD}."
    if n is not None:
        return f"🏠 Act Today: sell {fmt_shares(n)} {share_word(n)} of {t}; {_HOME_CARD}."
    return f"🏠 Act Today sells part of {t}; {_HOME_CARD} for the size."


def _conditional_kind(t, view_active):
    """"close" for a watch-the-close stop breach on `t`, else "report" for a report-day MAYBE
    trim / exit on `t`, else None (the close wins when a name has both)."""
    if not isinstance(view_active, list):
        return None
    close = report = False
    for item in view_active:
        if stale_withhold.subject(item).upper() != t:
            continue
        if conditional_exit.is_conditional(item):
            close = True
        elif report_window.is_conditional_trim(item):
            report = True
    return "close" if close else ("report" if report else None)


def line(answer, action, *, released, producer_detail, ticker, view_active) -> dict:
    """One position's detail. `answer`: `stale_withhold.name_sell(read, ticker)`; `action`: the
    playbook flag; `released`: the event has printed (the producer's released text stands);
    `producer_detail`: the playbook's own detail; `view_active`: the verified Act Today view's
    `active` list when the book is CURRENT, else None. `refresh` is True exactly when `detail`
    carries "🔄 Refresh from Home." (the caller must then draw the one Refresh button). Never
    raises (an exception fails closed)."""
    t = ""
    try:
        t = _norm(ticker)
        if released:
            return _result(producer_detail, "released", False)
        if not t:
            return _fail_closed(action, producer_detail, "")
        if not isinstance(answer, dict):
            return _fail_closed(action, producer_detail, t)
        state = answer.get("state")
        if state == "sells":
            entry = answer.get("entry")
            if isinstance(entry, dict) and entry.get("floor") is True and answer.get("text"):
                return _result(answer["text"], "floor")      # name_sell's own words, verbatim
            return _result(_sale_text(t, entry), "sells", False)
        if state == "none":
            kind = _conditional_kind(t, view_active)
            if kind == "close":
                return _result(f"🏠 Act Today: watch the close on {t}; {_HOME_CARD}.",
                               "conditional_close", False)
            if kind == "report":
                return _result(f"🏠 Act Today: a sale of {t} that applies only if it hasn't "
                               f"reported yet; {_HOME_CARD}.", "conditional_report", False)
            if action == "PROTECT":
                return _result(f"🏠 Act Today has no sale of {t}: any sale before the release "
                               "is its call.", "none", False)
            return _result(producer_detail, "producer", False)
        if state in ("withheld", "unread"):
            if action in _NO_READ_ACTIONS and answer.get("text"):
                return _result(answer["text"], state)
            return _fail_closed(action, producer_detail, t)
        return _fail_closed(action, producer_detail, t)
    except Exception:
        try:
            return _fail_closed(action, producer_detail, t)
        except Exception:
            return {"detail": str(producer_detail), "state": "producer", "refresh": False}


def _active_of(read):
    """The verified view's `active` list, only when the book is CURRENT (else None)."""
    try:
        book = read.get("book")
        view = read.get("view")
        if (isinstance(book, dict) and book.get("state") == stale_withhold.CURRENT
                and isinstance(view, dict) and isinstance(view.get("active"), list)):
            return view["active"]
    except Exception:
        pass
    return None


def relay_playbooks(playbooks, read) -> dict:
    """`build_event_playbooks`' output with every position's `detail` relayed (new dicts; the
    input is never mutated). `read` is `_verified_act_today_read()` (None = couldn't check).
    `name_sell` runs once per distinct ticker across all events. `refresh` is True when any line
    carries "🔄 Refresh from Home." (the page must draw the button). A per-position exception
    fails that line closed; a whole-call failure fails every PROTECT / WATCH / HOLD line closed
    when the shape allows it, else returns the input unchanged. Never raises."""
    try:
        return _relay(playbooks, read)
    except Exception:
        try:
            return _all_closed(playbooks)
        except Exception:
            return {"playbooks": playbooks, "refresh": False}


def _all_closed(playbooks) -> dict:
    if not isinstance(playbooks, list):
        return {"playbooks": playbooks, "refresh": False}
    out = []
    for pb in playbooks:
        try:
            new_pb = dict(pb)
            new_pb["positions"] = [
                _closed_position(p, bool(pb.get("released"))) for p in pb.get("positions", [])]
            out.append(new_pb)
        except Exception:
            out.append(pb)
    return {"playbooks": out, "refresh": False}


def _closed_position(pos, released):
    if not isinstance(pos, dict) or released:
        return pos
    res = _fail_closed(pos.get("action"), pos.get("detail"), _norm(pos.get("ticker")))
    return {**pos, "detail": res["detail"]}


def _relay(playbooks, read) -> dict:
    if not isinstance(playbooks, list):
        return {"playbooks": playbooks, "refresh": False}
    active = _active_of(read) if isinstance(read, dict) else None
    answers: dict = {}                 # TICKER -> name_sell answer (None = the call raised)
    refresh = False
    out = []
    for pb in playbooks:
        if not isinstance(pb, dict) or not isinstance(pb.get("positions"), list):
            out.append(pb)
            continue
        released = bool(pb.get("released"))
        positions = []
        for pos in pb["positions"]:
            if not isinstance(pos, dict):
                positions.append(pos)
                continue
            try:
                t = _norm(pos.get("ticker"))
                if t and t not in answers:
                    try:
                        answers[t] = stale_withhold.name_sell(read, t)
                    except Exception:
                        answers[t] = None
                res = line(answers.get(t), pos.get("action"), released=released,
                           producer_detail=pos.get("detail"), ticker=t, view_active=active)
            except Exception:
                res = _fail_closed(pos.get("action"), pos.get("detail"), "")
            refresh = refresh or res["refresh"]
            positions.append({**pos, "detail": res["detail"]})
        out.append({**pb, "positions": positions})
    return {"playbooks": out, "refresh": refresh}

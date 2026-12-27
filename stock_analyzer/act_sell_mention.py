"""Gate module: when 📡 Signals / 🔔 Catalyst Watch say a held name has an Act Today
sell (U6b C1, docs/plans/signals-catalyst-act-trim-mention-u6b.md §2.1).

The decision: a standing page may name "this ticker has a sell in today's Act Today
call" only when Home's Act Today is verified for TODAY'S book, and it never quotes a
size (🏠 Home owns the number). Display only for 📡 Signals / 🔔 Catalyst Watch / 🔗 Risk
Analysis / ⚖️ Rebalancer; on 📈 Analysis a sold name's add clause and add-on sizing are
suppressed (`analysis_plan_note`, AnalysisHoldVsActTrim 2026-11-30). Pure (no
streamlit, no I/O; inputs are never mutated) so app.py stays render-only.

  verified_view(...)         -> the Act Today view | None   (guard 6: Risk Analysis beta card)
  verified_sells(...)        -> set[str] | None
  verified_sell_cover(...)   -> {TICKER: {"exit", "shares"}} | None   (DeferSizeBlind)
  unverified_caption(surface[, ticker]) -> str
  card_tag(ticker, sells)    -> str                (an expander-header suffix)
  signals_card_line(...)     -> str | None
  catalyst_line(...)         -> str | None
  signals_headline(...)      -> {"head": dict, "line": str | None}
  signals_no_alerts_note(sells) -> (kind, text)  (Signals' no-alerts line)
  catalyst_header_label(action) -> str         (Catalyst Watch card header word)
  analysis_plan_note(ticker, verdict, sells, *, held, covered=False, reduce_call=False) -> dict
                              (📈 Analysis Trade Plan: line / caption / act_sell / show_add
                              / hold_subject for a held name; AnalysisHoldVsActTrim)

THE None-vs-empty-set CONTRACT (the offline-sentinel rule):
  None       = COULDN'T CHECK (Home not built, the Brief failed, the book changed since
               the build, the build is from an earlier ET day, or the view is offline).
               Nothing is mentioned and the caller shows `unverified_caption`.
  set()      = CHECKED, Act Today sells nothing. Only then may 📡 Signals keep its green
               all-clear headline.
  {"SNOW"}   = checked and firing.
Every helper treats a None `sells` as "no mention" and never as an empty set.

The sell set is the key set of `act_sell_cover.view_sell_cover` (the same set as
`held_trim_owner.view_sell_tickers`; never re-derived here): the one notion of "Act
Today sells T" the Tune-up, Risk Analysis and Rebalancer already defer to. "Today" is the ET build date: `built_date` (the synth memo's `date`, stamped with
`_today_et()`) must equal `today` (also ET); the containers run UTC, so no clock is read
in this module.

No `$`, `**`, `<` or `>` in any produced text (rendered through st.info / st.caption and
markdown expander labels).
"""
from __future__ import annotations

from datetime import date, datetime

from stock_analyzer import act_sell_cover, coord_freshness

# 🔔 Catalyst Watch playbook action -> the word the card line uses. MONITOR is shown as
# "Watch" (Consistency #2). The playbook's internal action value is never changed.
CATALYST_ACTION_LABELS = {
    "EXIT": "Exit",
    "REDUCE": "Reduce",
    "ACT_TODAY": "Act Today",   # SellSignalEitherOr: the Playbook relays 🏠 Act Today for a Sell name
    "MONITOR": "Watch",
    "HOLD": "Hold",
    "HOLD_OR_ADD": "Hold or add",
}
# An action we have no word for reads as this (never the raw internal value).
_GENERIC_ACTION_LABEL = "earnings"

# Playbook actions that are themselves a sell: the card gets the same line as a Signals trim.
# ACT_TODAY is deliberately NOT here: that row already says "see the Sell card on 🏠 Act Today"
# (`sell_signal_trim.playbook_relay`), so a second "has a sell" line under it would be a second voice.
_CATALYST_SELL_ACTIONS = frozenset({"EXIT", "REDUCE"})

_TAG = " · 🏠 Act Today sell"

_EARLIER_DAY = "out of date, or built on an earlier day"
_SIGNALS_CATALYST_CAPTION = (
    "⚠️ This page couldn't be checked against today's Act Today calls "
    f"(🏠 Home's Act Today isn't available for the current book: not built yet, failed, "
    f"{_EARLIER_DAY}), so a card here may sit beside an Act Today sell on the same name."
)
# The 🔗 Risk Analysis (EW C3) and ⚖️ Rebalancer (EW C4) captions as they read at HEAD,
# with the date clause added inside the parenthesis (U6b-5 (a)).
_RISK_CAPTION = (
    "⚠️ Today's Act Today calls couldn't be checked against this card "
    f"(🏠 Home's Act Today isn't available for the current book: not built yet, failed, "
    f"{_EARLIER_DAY}), so it may repeat a sell Act Today already sizes for {{who}}."
)
# B1 C6 (RaSectorCapCoverParity): the 🔗 Risk Analysis sector Hard Cap card's twin of the
# Home cover line; `{sector}` is the sector name as written.
_RISK_SECTOR_CAPTION = (
    "⚠️ Today's Act Today sales weren't checked for the {sector} trim "
    f"(🏠 Home's Act Today isn't available for the current book: not built yet, failed, "
    f"{_EARLIER_DAY}), so it is sized before any same-day sale; open 🏠 Home first."
)
_REBALANCER_CAPTION = (
    "⚠️ Trim rows below aren't checked against today's Act Today calls "
    f"(🏠 Home's Act Today isn't available for the current book: not built yet, failed, "
    f"{_EARLIER_DAY}), so a trim here may repeat a sell Act Today already sizes."
)


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _as_set(sells) -> set[str] | None:
    """An upper-cased copy of `sells`, or None (None / not a collection = couldn't check)."""
    if sells is None or isinstance(sells, (str, bytes, dict)):
        return None
    try:
        return {n for n in (_norm(x) for x in sells) if n}
    except TypeError:
        return None


def verified_view(*, reduce_state, session_brief_offline, freshness, built_date, today,
                  view) -> dict | None:
    """The Act Today `view` itself when today's Act Today is verified for TODAY'S book, else
    None = couldn't check. The guard-6 accessor for 🔗 Risk Analysis's beta card
    (`tuneup_decision.decide` reads risk-off names from the view, not just the cover map): the
    same five gate legs as `verified_sell_cover`, which is built on this.

    None unless ALL hold: `reduce_state == "ready"` (`_coord_cache_state("_reduce_calls")`);
    `session_brief_offline` is falsy (`_daily_brief_offline`); `freshness` is
    `coord_freshness.FRESH` (the book hasn't changed since the Brief); `built_date` (the
    ET date Home's build was stored for) equals `today` (ET); and the view is online
    (`act_sell_cover.view_sell_cover` is not None). The view is returned as is (never
    copied or mutated)."""
    if reduce_state != "ready" or session_brief_offline:
        return None
    if freshness != coord_freshness.FRESH:
        return None
    if isinstance(today, datetime):
        today = today.date()
    if not isinstance(today, date) or built_date is None:
        return None
    if str(built_date).strip() != today.isoformat():
        return None
    return view if act_sell_cover.view_sell_cover(view) is not None else None


def verified_sell_cover(*, reduce_state, session_brief_offline, freshness, built_date,
                        today, view) -> dict | None:
    """The cover map ({TICKER: {"exit", "shares"}}, `act_sell_cover`) of today's Act Today
    sells, or None = couldn't check. DeferSizeBlind: the same five gate legs as
    `verified_sells` (which is this map's key set), so a surface that needs the SIZE of
    a sell reads it behind the same verification.

    `act_sell_cover.view_sell_cover(verified_view(...))`: None unless every leg of
    `verified_view` holds (see there). An empty map means "checked, Act Today sells
    nothing"."""
    return act_sell_cover.view_sell_cover(verified_view(
        reduce_state=reduce_state, session_brief_offline=session_brief_offline,
        freshness=freshness, built_date=built_date, today=today, view=view))


def verified_sells(*, reduce_state, session_brief_offline, freshness, built_date, today,
                   view) -> set[str] | None:
    """The set of upper-cased tickers Act Today sells today, or None = couldn't check.

    The key set of `verified_sell_cover` (same five legs; see there). An empty set means
    "checked, Act Today sells nothing". Membership is unchanged by DeferSizeBlind: a
    name appears here whatever the size of its sell, so 📡 Signals / 🔔 Catalyst Watch
    keep naming it and never quote a size."""
    cov = verified_sell_cover(
        reduce_state=reduce_state, session_brief_offline=session_brief_offline,
        freshness=freshness, built_date=built_date, today=today, view=view)
    return None if cov is None else set(cov)


def unverified_caption(surface, ticker=None, *, why=None) -> str:
    """The caption shown INSTEAD of a mention when `verified_sells` is None.

    `why` (A6 C5): None keeps the text below for every existing caller. "unread" / "changed" /
    "offline" states the withheld decision from the one wording source
    (`stale_withhold.text`): "No decision on T ..." for a "risk" / "analysis" caption with a
    ticker, else "No sell decision ...".

    surface "signals" / "catalyst" (the new pages), "risk" (🔗 Risk Analysis single-name
    card; `ticker` names the card's ticker, "that name" when omitted), "risk_sector"
    (🔗 Risk Analysis sector Hard Cap card; `ticker` is the SECTOR name as written, "sector"
    when omitted), "rebalancer"
    (⚖️ trim rows) and "analysis" (📈 Analysis Trade Plan for a held name; `ticker`
    names it, "this name" when omitted). An unknown surface gets the Signals / Catalyst
    text (never raises)."""
    if why is not None:
        from stock_analyzer import stale_withhold  # lazy: stale_withhold is a heavier module
        if surface in ("risk", "analysis") and _norm(ticker):
            return stale_withhold.text(why, ticker=ticker)
        return stale_withhold.text(why, noun="sell")
    if surface == "analysis":
        return (f"⚪ Couldn't check today's Act Today call for {_norm(ticker) or 'this name'} "
                f"(🏠 Home's Act Today isn't available for the current book: not built yet, "
                f"failed, {_EARLIER_DAY}); open 🏠 Home before acting on the plan below.")
    if surface == "risk":
        who = _norm(ticker) or "that name"
        return _RISK_CAPTION.format(who=who)
    if surface == "risk_sector":
        return _RISK_SECTOR_CAPTION.format(sector=str(ticker or "").strip() or "sector")
    if surface == "rebalancer":
        return _REBALANCER_CAPTION
    return _SIGNALS_CATALYST_CAPTION


def card_tag(ticker, sells) -> str:
    """" · 🏠 Act Today sell" when `ticker` is in `sells`, else "" (also for None)."""
    s = _as_set(sells)
    return _TAG if s is not None and _norm(ticker) in s else ""


def _in(ticker, sells) -> bool:
    s = _as_set(sells)
    return s is not None and bool(_norm(ticker)) and _norm(ticker) in s


def _sell_text(t) -> str:
    return (f"🏠 {t} has a sell in today's Act Today call (see 🏠 Home for the size). "
            f"Follow that call first; once it is logged this card is re-sized from your "
            f"new book, so it is not a second sale on top of it.")


def signals_card_line(ticker, card_type, sells) -> str | None:
    """The st.info line under a 📡 Signals card for a name Act Today sells, else None.

    trim / review -> the "follow that call first, not a second sale" text; add -> "not a
    reason to add today"; any other card type -> a neutral "follow that call first"."""
    if not _in(ticker, sells):
        return None
    if card_type in ("trim", "review"):
        return _sell_text(ticker)
    if card_type == "add":
        return (f"🏠 {ticker} has a sell in today's Act Today call (see 🏠 Home). Follow "
                f"that call first; this card is not a reason to add to {ticker} today.")
    return (f"🏠 {ticker} has a sell in today's Act Today call (see 🏠 Home). Follow that "
            f"call first.")


def catalyst_line(ticker, playbook_action, sells) -> str | None:
    """The st.info line under a 🔔 Catalyst Watch card for a name Act Today sells, else None.

    EXIT / REDUCE -> the same text as a Signals trim. Any other action -> "Do that first;
    this card's {label} plan applies to any shares you keep" (label per
    `CATALYST_ACTION_LABELS`; an unmapped action reads "earnings")."""
    if not _in(ticker, sells):
        return None
    if playbook_action == "ACT_TODAY":
        return None
    if playbook_action in _CATALYST_SELL_ACTIONS:
        return _sell_text(ticker)
    label = CATALYST_ACTION_LABELS.get(playbook_action, _GENERIC_ACTION_LABEL) \
        if isinstance(playbook_action, str) else _GENERIC_ACTION_LABEL
    # HOLD_OR_ADD: the same "not a reason to add" clause 📡 Signals gives an add card
    # on a sold name, so the two pages agree (Opus review 2026-11-25).
    tail = (f", and it is not a reason to add to {ticker} today"
            if playbook_action == "HOLD_OR_ADD" else "")
    return (f"🏠 {ticker} has a sell in today's Act Today call (see 🏠 Home for the size). "
            f"Do that first; this card's {label} plan applies to any shares you keep{tail}.")


_SILENT_NOTE = {"line": None, "caption": None, "act_sell": False, "show_add": True,
                "hold_subject": None}
_ANALYSIS_HEAD = ("🏠 {t} has a sell in today's Act Today call (see 🏠 Home for the "
                  "size). ")


# Option B C1b: the 🏠 Research a Stock box sits on Home, above the Act Today cards, so its
# line states the call and says where the size is, with none of Analysis's page clauses.
RESEARCH_SELL_LINE = ("🏠 {t} has a sell in today's Act Today call; the size is on its "
                      "Act Today card below. Follow that call first.")

# Batch 1b C3c: a RELAYED row (🔍 Market Scanner; 🔔 Catalyst Watch since C3d) sits on a table with no
# Act Today card of its own, so its line states the call and says where the size is, with none of
# Analysis's page clauses.
RELAY_SELL_LINE = ("🏠 {t} has a sell in today's Act Today call (see 🏠 Home for the size). "
                   "Follow that call first.")
RELAY_SURFACES = frozenset({"scanner", "catalyst"})


def analysis_plan_note(ticker, verdict, sells, *, held, covered=False,
                       reduce_call=False, surface="analysis", why=None) -> dict:
    """What 📈 Analysis → Trade Plan says about a HELD name Act Today sells
    (AnalysisHoldVsActTrim, 2026-11-30) -> ALWAYS the keys `line`, `caption`,
    `act_sell`, `show_add`, `hold_subject`. Never raises (any error reads as the
    silent result) and never mutates `sells`.

    `sells` = `verified_sells(...)` (None = couldn't check). `held` falsy -> silent
    (line / caption None, act_sell False, show_add True, hold_subject None).
    `sells` None (or not a collection) -> silent except `caption` =
    `unverified_caption("analysis", ticker)`. Checked and the name not sold -> silent.
    The name sold -> `act_sell` True, `show_add` False and `line` by `verdict`:
    "hold" (hold only the shares you keep; not a reason to add), "buy" (the Buy rating
    is not a reason to add; no add-on size), "sell" (the exit plan applies to the shares
    you keep), anything else the neutral "Follow that call first." `hold_subject` is set
    ("the shares you keep after today's Act Today sell") only for a sold name with
    verdict "hold", even when `covered`.

    `covered` = a stronger banner on the page already speaks for this name (a stop
    breach, the Reduce/Exit box, the page's own "Reduce/Exit cross-check unavailable"
    caption): no second `line` or `caption`, while `act_sell` / `show_add` still carry
    the decision. `reduce_call` = the page's raw, verified Reduce/Exit check names this
    held name: `show_add` is then False whatever `sells` says (tightening only; the
    verified set can be None, e.g. after a trade is logged, while the raw check fires).
    No size is quoted (🏠 Home owns the number). No `$`, `**`, `<` or `>`
    in any text.

    `surface` "analysis" (default) words the line for 📈 Analysis. "research" (the 🏠 Research
    a Stock box, which sits on Home above the Act Today cards) words it `RESEARCH_SELL_LINE`
    whatever the verdict: no "see 🏠 Home", no "this page's ..." clause, no exit-plan clause;
    every other key is unchanged. A surface in `RELAY_SURFACES` (🔍 Market Scanner; 🔔 Catalyst
    Watch since C3d; batch 1b C3c) words it
    `RELAY_SELL_LINE` the same way: the call and where the size is, nothing else.

    `why` (A6 C7): None is HEAD, byte for byte. "changed" / "unread" / "offline" (from
    `stale_withhold.analysis_read`) says why `sells` is None: the caption is then the withheld
    decision (`unverified_caption("analysis", ticker, why=why)`, none when `covered`) and
    `show_add` is False (no add on a name whose sale couldn't be read). A verified `sells`
    collection ignores `why`."""
    try:
        if not held:
            return dict(_SILENT_NOTE)
        if why is not None and _as_set(sells) is None:
            out = dict(_SILENT_NOTE)
            out["show_add"] = False
            if not covered:
                out["caption"] = unverified_caption("analysis", ticker, why=why)
            return out
        out = _plan_note(ticker, verdict, sells, covered)
        if surface == "research" and out.get("line"):
            out["line"] = RESEARCH_SELL_LINE.format(t=_norm(ticker))
        elif surface in RELAY_SURFACES and out.get("line"):
            out["line"] = RELAY_SELL_LINE.format(t=_norm(ticker))
        if reduce_call:
            out["show_add"] = False
        return out
    except Exception:
        return dict(_SILENT_NOTE, show_add=not reduce_call)


def _plan_note(ticker, verdict, sells, covered) -> dict:
    """`analysis_plan_note` for a held name, before the `reduce_call` leg."""
    try:
        s = _as_set(sells)
        if s is None:
            out = dict(_SILENT_NOTE)
            if not covered:
                out["caption"] = unverified_caption("analysis", ticker)
            return out
        if not _in(ticker, s):
            return dict(_SILENT_NOTE)
        t = _norm(ticker)
        head = _ANALYSIS_HEAD.format(t=t)
        subject = None
        if verdict == "hold":
            subject = "the shares you keep after today's Act Today sell"
            tail = ("Follow that call first; hold only the shares you keep after it, and "
                    f"this page is not a reason to add to {t} today.")
        elif verdict == "buy":
            tail = (f"Follow that call first; this page's Buy rating is not a reason to "
                    f"add to {t} today, so no add-on size is shown.")
        elif verdict == "sell":
            tail = "Follow that call first; this exit plan applies to any shares you keep after it."
        else:
            tail = "Follow that call first."
        return {"line": None if covered else head + tail, "caption": None,
                "act_sell": True, "show_add": False, "hold_subject": subject}
    except Exception:
        return dict(_SILENT_NOTE)


def catalyst_header_label(action) -> str:
    """The word a 🔔 Catalyst Watch card HEADER shows for a playbook action.

    `CATALYST_ACTION_LABELS` ("Exit", "Reduce", "Watch", "Hold", "Hold or add"), so the
    header never prints the raw internal value ("HOLD_OR_ADD"; EWSiblings (23)). An
    unmapped action reads as itself with underscores as spaces, capitalised (a header
    needs a word; the card line's generic "earnings" fallback would read oddly there)."""
    a = str(action or "").strip()
    if a in CATALYST_ACTION_LABELS:
        return CATALYST_ACTION_LABELS[a]
    return a.replace("_", " ").capitalize() if a else "Earnings"


# 📡 Signals' alerts section when there are no alerts (EWSiblings (25)).
_ALERTS_CLEAR = "✅ No active alerts — portfolio is within normal parameters."
_ALERTS_NONE_BUT_ACT_SELL = ("ℹ️ No active alerts on this page — today's Act Today call "
                             "still has a sell (see 🏠 Home).")


def signals_no_alerts_note(sells) -> tuple[str, str]:
    """`(kind, text)` for 📡 Signals' alerts section on a day with no alerts.

    `sells` = `verified_sells(...)`. A non-empty set -> ("info", …): the green "within
    normal parameters" all-clear would contradict a live Act Today sell. The text points
    to 🏠 Home, never "above": when every sold name has its own Signals card, nothing
    above the alerts section names it (the tagged cards render below). An empty
    set or None (couldn't check; the unverified caption shows above) -> ("success", the
    unchanged all-clear)."""
    s = _as_set(sells)
    if s:
        return "info", _ALERTS_NONE_BUT_ACT_SELL
    return "success", _ALERTS_CLEAR


def _join(names) -> str:
    n = sorted(names)
    if len(n) <= 1:
        return "".join(n)
    return ", ".join(n[:-1]) + " and " + n[-1]


def signals_headline(head, sells, card_tickers, breach_named) -> dict:
    """Fold the Act Today sells into the 📡 Signals headline -> {"head", "line"}.

    `head` = `signals_headline.decide(...)` (a dict with kind / text / note). `sells` =
    `verified_sells(...)`: None -> the head is returned unchanged (the very same object)
    and `line` is None (the caller shows `unverified_caption("signals")`).
    `breach_named` = tickers the headline / alerts already name with the Brief's sell
    clause; they are excluded so a stop breach isn't announced twice.

    kind `clear` with a named sold name -> a NEW head of kind `act_elsewhere` (blue
    info; the green all-clear never shows on a day Act Today sells a name), `line` None.
    A `clear` head with an empty `sells` set comes back unchanged (the same object).
    Every other kind -> the head unchanged (the same object), `line` = the sold names
    this page has no card for, or None when there are none."""
    s = _as_set(sells)
    if s is None:
        return {"head": head, "line": None}
    named = s - {n for n in (_norm(x) for x in (breach_named or ())) if n}
    kind = head.get("kind") if isinstance(head, dict) else None
    if kind == "clear":
        if not named:
            return {"head": head, "line": None}
        verb = "has" if len(named) == 1 else "have"
        return {"head": {"kind": "act_elsewhere", "note": None,
                         "text": (f"ℹ️ No signal-driven trades on this page, but {_join(named)} "
                                  f"{verb} a sell in today's Act Today call (🏠 Home).")},
                "line": None}
    have_card = {n for n in (_norm(x) for x in (card_tickers or ())) if n}
    rest = named - have_card
    if not rest:
        return {"head": head, "line": None}
    verb = "has" if len(rest) == 1 else "have"
    pron = "it" if len(rest) == 1 else "them"
    return {"head": head,
            "line": (f"🏠 Also in today's Act Today call: {_join(rest)} {verb} a sell (see "
                     f"🏠 Home); this page has no card of its own for {pron}.")}

"""Gate module: what the 🔧 Tune-up / 🔗 Risk Analysis beta card tells the owner today
(A4 C1, TuneupSellNotDecided; docs/plans/lane-b-design-risk-check.md section 1, owner 2026-12-21).

Tune-up never sells. The app's only beta sale is 🏠 Act Today's risk-off trim, so the beta card
states a DECISION about that sale (or "no decision" when the check couldn't run) and never a
size, a share count or a "Sell" line of its own. Pure (no streamlit, no I/O; inputs are never
mutated; every function returns a result and never raises) so app.py stays render-only:

  find_beta_rec(recs)            -> the first HIGH / MEDIUM beta rec | None
  beta_hold_names(rec)           -> names Grow Today adds nothing to while beta is high
  risk_off_names(view)           -> names today's risk-off trim sells | None (view offline)
  decide(view, *, ...)           -> {"state", "reason", "text", "names"}
  strip_beta_sale(items)         -> items with the beta card's sale fields blanked (guard 1)
  called_from_basis(basis)       -> True / False / None (is a margin call on file)
  beta_card_view(rec, decision)  -> the strings the card renders

Guards implemented here (the numbering of the design's risk check):
  guard 1  strip-before-settlers: `strip_beta_sale` blanks the beta card's `subject`,
           `trim_shares` and `beta_levers["trim"]` BEFORE `held_trim_owner.reconcile_tuneup`,
           `tuneup_cover.reconcile_trim_drivers` and `standing_trim_settle.settle_same_name`
           run, so no settler can drop the beta card as "covered", annotate it, or size a
           single-name card against a beta sale the card no longer makes.
  guard 4  hold names from the raw rec: `beta_hold_names` reads `risk_advisor.
           trim_target_tickers` on the UNSTRIPPED beta rec (the same names Grow Today's
           G-01 blocks adds on, `daily_briefing._trim_targets` with reason beta, including a
           subject ranked 4th or lower) and never the Sharpe card's names.
  guard 5  a risk-off card folded into a same-name sale (`act_name_collapse`) still counts:
           `risk_off_names` reads the view's `collapsed` list; a view without one can't be
           read (None, so unchecked), never guessed from the `act_name_collapse.RIDER_KEY` hosts.

The first matching state wins: unread, risk_off, unchecked, act_sells_subject, no_trim.
`UNREAD_TEXT` is the shared source for the stale-after-trade wording: StaleAfterTrade's planned
`stale_withhold` (lane A step A6) adopts it, or replaces it; whichever ships second wires into
the other.

Every threshold in a text is imported from `constants.py` (no literal here). No `$`, `**` or
share count in any produced text (🙈 Hide values masks shares; the strings render unmasked).
"""
from __future__ import annotations

from stock_analyzer import act_name_collapse, act_sell_cover
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
)
from stock_analyzer.risk_advisor import trim_target_tickers

STATE_UNREAD = "unread"
STATE_RISK_OFF = "risk_off"
STATE_UNCHECKED = "unchecked"
STATE_ACT_SELLS = "act_sells_subject"
STATE_NO_TRIM = "no_trim"
_STATES = frozenset({STATE_UNREAD, STATE_RISK_OFF, STATE_UNCHECKED, STATE_ACT_SELLS,
                     STATE_NO_TRIM})

UNREAD_TEXT = ("No beta decision: 🏠 Home's last check isn't for your current book today (your "
               "holdings changed after it, or it hasn't run today). 🔄 Refresh from Home.")
RISK_OFF_TEXT = "No beta trim today: today's beta sale is 🏠 Act Today's risk-off trim of {names}."
# Time-neutral ("already sold", not "today"): the source, the Brief's `risk_off_done_tickers`,
# counts sales since the last session, so on a closed day "today" would be wrong.
RISK_OFF_DONE_TEXT = ("No beta trim today: 🏠 Act Today's risk-off trim of {names}, the app's "
                      "beta sale, is already sold.")
# `risk_off_held_tickers` (lane B RiskOffCompounds C2): the pace holds the next risk-off trim
# after a risk-off sale of ANY size on an earlier session, so this text claims no size sold.
RISK_OFF_HELD_TEXT = ("No beta trim today: 🏠 Act Today holds the next risk-off trim of {names}, "
                      "after a risk-off sale on an earlier session.")
RISK_OFF_DONE_HELD_TEXT = ("No beta trim today: 🏠 Act Today's risk-off trim of {done}, the "
                           "app's beta sale, is already sold; 🏠 Act Today holds the next "
                           "risk-off trim of {held}, after a risk-off sale on an earlier "
                           "session.")
UNCHECKED_VIEW_TEXT = ("No beta decision today: 🏠 Act Today couldn't be built, so today's "
                       "risk-off trim, the app's only beta sale, couldn't be checked.")
UNCHECKED_RISK_OFF_TEXT = ("No beta decision today: the risk-off check, the app's only beta "
                           "sale, couldn't fully run; 🏠 Act Today's warning says what wasn't "
                           "checked.")
UNCHECKED_ERROR_TEXT = "No beta decision today: this check couldn't run."
ACT_SELLS_TEXT = ("No beta trim today: Act Today's {t} {noun} comes first; this card re-checks "
                  "beta after it's logged.")
NO_TRIM_TEXT = (f"No beta trim today: the app sells beta only through 🏠 Act Today's risk-off "
                f"trim, which arms when portfolio beta is {PORTFOLIO_BETA_ELEVATED:.1f} or "
                f"higher and the market is risk-off (the S&P 500 below its {RISK_OFF_TREND_MA}-day "
                f"average, or VIX at {RISK_OFF_VIX_LEVEL:g} or higher). Today's Act Today has no "
                f"risk-off trim.")
MEASURE_HIGH = (f"Portfolio beta is above both the {PORTFOLIO_BETA_ELEVATED:.1f} target and the "
                f"{PORTFOLIO_BETA_CEILING:.1f} ceiling.")
MEASURE_MEDIUM = (f"Portfolio beta is above the {PORTFOLIO_BETA_ELEVATED:.1f} target (ceiling "
                  f"{PORTFOLIO_BETA_CEILING:.1f}).")
ROOT_CAUSE_TEXT = "The names below add the most beta (each name's beta × its weight)."
HOLD_TEXT = ("Adds held: 📈 Grow Today adds nothing to {names} while portfolio beta is above "
             + f"{PORTFOLIO_BETA_ELEVATED:.1f}.")
CALLED_TEXT = ("🚨 Net capital is at or below zero (from your last cash entry): meet the margin "
               "call at Robinhood today. The app doesn't size a sale for it yet.")

_HOT = ("HIGH", "MEDIUM")


def _norm(t) -> str:
    return str(t).strip().upper() if isinstance(t, str) else ""


def _join(names) -> str:
    """"A" / "A and B" / "A, B and C", in the order given."""
    n = [str(x) for x in names]
    if len(n) < 2:
        return "".join(n)
    *head, last = n
    return ", ".join(head) + " and " + last


def _result(state, reason, text, names=()) -> dict:
    return {"state": state, "reason": reason, "text": text, "names": tuple(names)}


def find_beta_rec(recs) -> dict | None:
    """The first dict with `type == "beta"` and `priority` HIGH or MEDIUM, else None
    (a non-list is None)."""
    if not isinstance(recs, (list, tuple)):
        return None
    for r in recs:
        if isinstance(r, dict) and r.get("type") == "beta" and r.get("priority") in _HOT:
            return r
    return None


def beta_hold_names(rec) -> tuple:
    """The names Grow Today adds nothing to while portfolio beta is high: the beta rec's
    `risk_advisor.trim_target_tickers` (its root tickers plus the name the card sells, which can
    rank 4th or lower). `()` for anything but a HIGH / MEDIUM beta rec; never the Sharpe names
    (guard 4: read from the RAW rec, before `strip_beta_sale`)."""
    try:
        if isinstance(rec, dict) and rec.get("type") == "beta" and rec.get("priority") in _HOT:
            return tuple(trim_target_tickers(rec))
    except Exception:
        pass
    return ()


def _dedup_names(items) -> list:
    out: list = []
    for it in items:
        n = _norm(it)
        if n and n not in out:
            out.append(n)
    return out


def risk_off_names(view) -> tuple | None:
    """The upper-cased tickers today's risk-off trim sells, in view order, or None when the Act
    Today view is offline (`act_sell_cover.view_sell_cover` is None = couldn't check).

    Reads every `active` item of kind `act_name_collapse.RISK_OFF_KIND`, then every `collapsed`
    one (a risk-off card folded into a same-name sale is still a risk-off sale, guard 5). A view
    whose `collapsed` is not a list can't be read (a host's `ticker` may be another name, so
    the `act_name_collapse.RIDER_KEY` hosts are not guessed from): None, which `decide` reads
    as unchecked. The real producer (`act_today_view`) always sets `collapsed` on an online view.
    () = checked, no risk-off trim."""
    try:
        if act_sell_cover.view_sell_cover(view) is None:
            return None
        collapsed = view.get("collapsed")
        if not isinstance(collapsed, list):
            return None
        kind = act_name_collapse.RISK_OFF_KIND
        active = view.get("active")
        active = active if isinstance(active, list) else []
        names = [it.get("ticker") for it in active if isinstance(it, dict) and it.get("kind") == kind]
        names += [it.get("ticker") for it in collapsed
                  if isinstance(it, dict) and it.get("kind") == kind]
        return tuple(_dedup_names(names))
    except Exception:
        return None


def _done_names(risk_off_done) -> list:
    """`risk_off_done` as upper-cased unique tickers; a bare str / bytes / dict or a
    non-iterable is no claim (an empty list)."""
    if risk_off_done is None or isinstance(risk_off_done, (str, bytes, dict)):
        return []
    try:
        return _dedup_names(list(risk_off_done))
    except TypeError:
        return []


def decide(view, *, subject=None, risk_off_unchecked=None, unread=False,
           risk_off_done=None, risk_off_held=None) -> dict:
    """What the beta card says today -> {"state", "reason", "text", "names"}; first match wins.

      unread                 `unread` is True (🏠 Home's check isn't for today's book).
      risk_off               today's Act Today carries a risk-off trim (reason "act"), or the
                             caller says it was sold today (`risk_off_done`, reason "done"),
                             or its next trim is held by the risk-off pace after a risk-off
                             sale on an earlier session (`risk_off_held`, reason "held"; any
                             size, so never worded as sold); both -> reason "done_held". A
                             None list makes no claim and contributes no names.
      unchecked              the view is offline (reason "view"), or `risk_off_unchecked` is not
                             None, the risk-off check couldn't fully run (reason "risk_off_check").
      act_sells_subject      Act Today sells the card's `subject` (an exit or a sized trim;
                             a watch-the-close stop or a MAYBE report-day trim is no sale there).
      no_trim                everything checked; the app sells no beta today.
    Any error reads as unchecked / "error"."""
    try:
        if unread is True:
            return _result(STATE_UNREAD, "stale", UNREAD_TEXT)
        names = risk_off_names(view)
        if names:
            return _result(STATE_RISK_OFF, "act", RISK_OFF_TEXT.format(names=_join(names)), names)
        # A view whose names couldn't be read is unchecked before the done list: a done sale
        # can't vouch for a risk-off trim on another name the failed read couldn't see (step-1
        # confirming review; offline views too, C1 full review). Online -> "error", offline ->
        # "view"; a failed read is never "no risk-off trim".
        if names is None:
            if act_sell_cover.view_sell_cover(view) is not None:
                return _result(STATE_UNCHECKED, "error", UNCHECKED_ERROR_TEXT)
            return _result(STATE_UNCHECKED, "view", UNCHECKED_VIEW_TEXT)
        done = _done_names(risk_off_done)
        held = [n for n in _done_names(risk_off_held) if n not in done]
        if done and held:
            return _result(STATE_RISK_OFF, "done_held", RISK_OFF_DONE_HELD_TEXT.format(
                done=_join(done), held=_join(held)), done + held)
        if done:
            return _result(STATE_RISK_OFF, "done", RISK_OFF_DONE_TEXT.format(names=_join(done)),
                           done)
        if held:
            return _result(STATE_RISK_OFF, "held", RISK_OFF_HELD_TEXT.format(names=_join(held)),
                           held)
        cover = act_sell_cover.view_sell_cover(view)
        if cover is None:
            return _result(STATE_UNCHECKED, "view", UNCHECKED_VIEW_TEXT)
        if risk_off_unchecked is not None:
            return _result(STATE_UNCHECKED, "risk_off_check", UNCHECKED_RISK_OFF_TEXT)
        if isinstance(subject, str) and subject.strip():
            entry = act_sell_cover.cover_for(cover, subject)
            if entry is not None:
                noun = "exit" if entry.get("exit") is True else "trim"
                t = _norm(subject)
                return _result(STATE_ACT_SELLS, "act", ACT_SELLS_TEXT.format(t=t, noun=noun), (t,))
        return _result(STATE_NO_TRIM, "none", NO_TRIM_TEXT)
    except Exception:
        return _result(STATE_UNCHECKED, "error", UNCHECKED_ERROR_TEXT)


def strip_beta_sale(items) -> list:
    """A NEW list in which each `type == "beta"` dict is a shallow copy with `subject`,
    `trim_shares`, `recommendation` and `expected_outcome` (the old "Sell ≈N% of X"
    text) None and, when `beta_levers` is a dict, `beta_levers["trim"]` None; every other
    item is passed through as the same object (guard 1: Tune-up never sells, so no settler may
    see a beta sale). Inputs are never mutated; a non-list is []."""
    if not isinstance(items, (list, tuple)):
        return []
    out: list = []
    for it in items:
        if isinstance(it, dict) and it.get("type") == "beta":
            new = {**it, "subject": None, "trim_shares": None,
                   "recommendation": None, "expected_outcome": None}
            levers = it.get("beta_levers")
            if isinstance(levers, dict):
                new["beta_levers"] = {**levers, "trim": None}
            out.append(new)
        else:
            out.append(it)
    return out


def called_from_basis(basis) -> bool | None:
    """Is a margin call on file, from the sizing basis string: "called" True; None, "unread" or
    any non-str None (couldn't read); any other str False."""
    if not isinstance(basis, str) or basis == "unread":
        return None
    return basis == "called"


def beta_card_view(rec, decision, *, called=None) -> dict:
    """The strings the beta card renders -> {"state", "decision", "measure", "root_cause",
    "hold_line", "called_line", "refresh"}. `decision` = `decide(...)`; one that is malformed
    reads as unchecked with `UNCHECKED_ERROR_TEXT`. `hold_line` (guard 4) shows only when the
    decision is risk_off / act_sells_subject / no_trim, or unchecked because the risk-off check
    couldn't fully run, and names exist. `called_line` shows in every state when `called` is
    True. `refresh` is True for the unread state. A `rec` that is not a HIGH / MEDIUM beta rec
    (`find_beta_rec` found none while the Brief still has a beta card) gets no decision beside
    no measure: unchecked with `UNCHECKED_ERROR_TEXT`, no measure / root cause / hold line, the
    called line per `called`, `refresh` False. Never raises."""
    try:
        if find_beta_rec([rec]) is None:
            return {"state": STATE_UNCHECKED, "decision": UNCHECKED_ERROR_TEXT, "measure": None,
                    "root_cause": None, "hold_line": None,
                    "called_line": CALLED_TEXT if called is True else None, "refresh": False}
        ok = (isinstance(decision, dict) and isinstance(decision.get("text"), str)
              and decision.get("text") and decision.get("state") in _STATES)
        state = decision["state"] if ok else STATE_UNCHECKED
        reason = decision.get("reason") if ok else "error"
        text = decision["text"] if ok else UNCHECKED_ERROR_TEXT
        pri = rec.get("priority") if isinstance(rec, dict) else None
        roots = rec.get("root_tickers") if isinstance(rec, dict) else None
        hold = None
        if (state in (STATE_RISK_OFF, STATE_ACT_SELLS, STATE_NO_TRIM)
                or (state == STATE_UNCHECKED and reason == "risk_off_check")):
            names = beta_hold_names(rec)
            if names:
                hold = HOLD_TEXT.format(names=_join(names))
        return {
            "state": state,
            "decision": text,
            "measure": MEASURE_HIGH if pri == "HIGH" else MEASURE_MEDIUM if pri == "MEDIUM" else None,
            "root_cause": ROOT_CAUSE_TEXT if isinstance(roots, list) and roots else None,
            "hold_line": hold,
            "called_line": CALLED_TEXT if called is True else None,
            "refresh": state == STATE_UNREAD,
        }
    except Exception:
        return {"state": STATE_UNCHECKED, "decision": UNCHECKED_ERROR_TEXT, "measure": None,
                "root_cause": None, "hold_line": None, "called_line": None, "refresh": False}

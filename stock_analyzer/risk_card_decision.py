"""Gate module: what the 🔗 Risk Analysis Sharpe / drawdown / volatility / tail-risk cards, the
OK captions, the risk banner, the metric tiles and the metric tooltips tell the owner today
(A4 C2, TuneupSellNotDecided siblings; docs/plans/lane-b-design-risk-check.md section 1, owner
2026-12-21).

These cards never sell. The app's sales are 🏠 Act Today's (a Sell signal, a deterioration exit,
a stop breach, the risk-off trim), so each card states a DECISION about today's sales of the
names it lists (read from the Act Today cover at render time) or "no decision" when that check
couldn't run, and never a size, a share count or a "Sell" line of its own. Pure (no streamlit,
no I/O, no session state, no date logic; inputs are never mutated; every function returns a
result and never raises) so app.py stays render-only. Does not import `risk_advisor` (the cards'
predicates are mirrored here and pinned to it by tests/test_risk_card_decision.py, so
`risk_advisor` can import this module without a cycle):

  unread_text(noun)                 -> the stale-after-trade text for one metric
  card_names(item)                  -> the upper-cased names a card lists, in order
  decide_card(rtype, names, cover, *, unread)  -> {"state","reason","text","names","hold_line"}
  decide_cards(items, cover, *, unread)        -> {rtype: decision} (first HIGH / MEDIUM per type)
  settle_sharpe_hold(decisions, items, brief_cards) -> decisions, Sharpe hold line kept only when
                                    the Brief's Sharpe card names the same names (Risk Analysis)
  ok_caption(rec, *, beta_decision) -> the OK card's decision line | None
  unmeasured_metrics(port_risk)     -> nouns of the metrics that couldn't be measured
  banner_view(recs, decisions, *, beta_view, port_risk) -> {"tone","text"}
  beta_tile / vol_tile / sharpe_tile / dd_tile (value) -> (label, delta_color) | None
  plan_tile_labels(), ROOT_BADGE_COLOUR, the PORTFOLIO_*_TIP texts

THE COVER is `act_sell_cover.view_sell_cover(view)`: {TICKER: {"exit", "shares"}}, None = the Act
Today view couldn't be built. A failed read is never "no sale" (unchecked, reason "view").

Every threshold in a text is imported from `constants.py` (no literal here). No `$`, `**` or
share count in any produced text (🙈 Hide values masks shares; the strings render unmasked).
"""
from __future__ import annotations

from stock_analyzer import act_sell_cover
from stock_analyzer.constants import (
    PORTFOLIO_BETA_CEILING,
    PORTFOLIO_BETA_ELEVATED,
    PORTFOLIO_DRAWDOWN_ACTION_MAX,
    PORTFOLIO_DRAWDOWN_HIGH_MAX,
    PORTFOLIO_DRAWDOWN_OK_MIN,
    PORTFOLIO_VOL_HIGH_PCT,
    PORTFOLIO_VOL_MEDIUM_PCT,
    RISK_OFF_TREND_MA,
    RISK_OFF_VIX_LEVEL,
    SHARPE_HIGH_RISK_MAX,
    SHARPE_MEDIUM_RISK_MAX,
    SHARPE_STRONG_MIN,
    TAIL_RATIO_ACTION_MIN,
    TAIL_RATIO_HIGH_MIN,
    TICKER_BETA_CRITICAL,
)
from stock_analyzer.severity import STEADY, WATCH, style

METRIC_TYPES = ("sharpe", "volatility", "drawdown", "tail_risk")
OK_TYPES = ("ok_beta", "ok_sharpe", "ok_drawdown")

STATE_UNREAD = "unread"
STATE_UNCHECKED = "unchecked"
STATE_ACT_SELLS = "act_sells"
STATE_NO_SALE = "no_sale"
STATE_NO_RULE = "no_rule"

# One wording source with `tuneup_decision.UNREAD_TEXT` (a test pins the equality for "beta").
_UNREAD_TEMPLATE = ("No {noun} decision: 🏠 Home's last check isn't for your current book today "
                    "(your holdings changed after it, or it hasn't run today). "
                    "🔄 Refresh from Home.")
# Same wording as `tuneup_decision.UNCHECKED_ERROR_TEXT` (pinned by a test); copied so this
# module never imports tuneup_decision (-> risk_advisor).
UNCHECKED_BETA_TEXT = "No beta decision today: this check couldn't run."
_UNCHECKED_VIEW = ("No {noun} decision today: 🏠 Act Today couldn't be built, so its sales of "
                   "{names} couldn't be checked.")
_UNCHECKED_VIEW_NO_NAMES = ("No {noun} decision today: 🏠 Act Today couldn't be built, so "
                            "today's sales couldn't be checked.")
_UNCHECKED_ERROR = "No {noun} decision today: this check couldn't run."
SHARPE_LEAD = "No Sharpe sale today: a low Sharpe sells nothing on its own."
DRAWDOWN_LEAD = "No drawdown sale today: a portfolio drawdown sells nothing on its own."
CONDITIONAL_CLAUSE = ("has a conditional trim on {names} (it applies only if the company hasn't "
                      "reported yet)")
# Two or more names (C2 part (i) confirming review: "the company" read as one company).
CONDITIONAL_CLAUSE_PLURAL = ("has conditional trims on {names} (each applies only if that company "
                             "hasn't reported yet)")
HOLD_LINE = "Adds held: 📈 Grow Today adds nothing to {names} while this card names them."
VOLATILITY_TEXT = ("No volatility trade today: neither 📈 Grow Today (the app's buys) nor "
                   "🏠 Act Today (its sales) has a rule on portfolio volatility.")
TAIL_TEXT = ("No tail-risk trade today: neither 📈 Grow Today (the app's buys) nor "
             "🏠 Act Today (its sales) has a rule on the CVaR / VaR ratio.")

OK_BETA_TEXT = (f"Portfolio beta is at or below the {PORTFOLIO_BETA_ELEVATED:.1f} target, so "
                "📈 Grow Today holds no adds for beta. ")
OK_SHARPE_TEXT = (f"No Sharpe hold: portfolio Sharpe is at or above {SHARPE_STRONG_MIN:.1f}, so "
                  "📈 Grow Today holds no adds for Sharpe.")
OK_DRAWDOWN_TEXT = (f"No drawdown sale: the 6-month max drawdown is shallower than "
                    f"{abs(PORTFOLIO_DRAWDOWN_OK_MIN):.0f}%.")

BANNER_OFFLINE_TEXT = ("No risk-metric decision: the risk cards couldn't be built from 🏠 Home's "
                       "last check (📋 Action Plan says why).")
BANNER_HEAD = "⚠️ Risk flags and today's decisions:"
BANNER_CLEAN_TEXT = ("✅ No risk-metric decision today: no beta, Sharpe, volatility, drawdown or "
                     "tail-risk card fires.")

_HOT = ("HIGH", "MEDIUM")
_NOUN = {"beta": "beta", "sharpe": "Sharpe", "volatility": "volatility",
         "drawdown": "drawdown", "tail_risk": "tail-risk"}
# port_risk keys (the producer's, as `risk_advisor` reads them) -> the noun an unmeasured one reads as
_MEASURED = (("beta", ("beta",)), ("volatility", ("ann_volatility",)),
             ("Sharpe", ("sharpe",)), ("drawdown", ("max_drawdown",)),
             ("tail risk", ("var_95_pct", "cvar_95_pct")))


def _join(names) -> str:
    """"A" / "A and B" / "A, B and C", in the order given."""
    n = [str(x) for x in names]
    if len(n) < 2:
        return "".join(n)
    *head, last = n
    return ", ".join(head) + " and " + last


def _norm(t) -> str:
    return str(t).strip().upper() if isinstance(t, str) else ""


def _dedup_names(items) -> list:
    out: list = []
    for it in items:
        n = _norm(it)
        if n and n not in out:
            out.append(n)
    return out


def _num(v) -> float | None:
    """A float, or None for None / bool / NaN / a non-number (the same reading as
    `risk_advisor._beta_ok`, so a tile and a card see the same metric)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _is_unread(flag) -> bool:
    """Fail toward unread: anything but exactly False / None reads unread when truthy (a numpy
    bool, 1, a non-empty str), and a flag whose truth value raises reads unread."""
    try:
        return flag is not None and flag is not False and bool(flag)
    except Exception:
        return True


def _cond_names(conditional) -> list:
    """`conditional` as upper-cased unique tickers; None, a bare str / bytes / dict or a
    non-iterable makes no claim (an empty list)."""
    if conditional is None or isinstance(conditional, (str, bytes, dict)):
        return []
    try:
        return _dedup_names(list(conditional))
    except Exception:
        return []


def unread_text(noun) -> str:
    """The stale-after-trade text for one metric ("beta" gives `tuneup_decision.UNREAD_TEXT`)."""
    return _UNREAD_TEMPLATE.format(noun=noun)


def card_names(item) -> tuple:
    """The upper-cased, de-duplicated names a card lists, in order: a Home card's `tickers`
    (a list of str), else a rec's `root_tickers[*]["ticker"]`. Bad input gives ()."""
    try:
        if not isinstance(item, dict):
            return ()
        tickers = item.get("tickers")
        if isinstance(tickers, (list, tuple)):
            names = _dedup_names(tickers)
            if names:
                return tuple(names)
        roots = item.get("root_tickers")
        if isinstance(roots, (list, tuple)):
            return tuple(_dedup_names(r.get("ticker") for r in roots if isinstance(r, dict)))
    except Exception:
        pass
    return ()


def _result(state, reason, text, names=(), hold_line=None) -> dict:
    return {"state": state, "reason": reason, "text": text, "names": tuple(names),
            "hold_line": hold_line}


def decide_card(rtype, names, cover, *, unread=False, conditional=None) -> dict:
    """What one risk card says today -> {"state", "reason", "text", "names", "hold_line"};
    first match wins.

    volatility / tail_risk   state "no_rule": the same text whatever the cover or `unread` (no
                             buy or sale rule reads either metric).
    sharpe / drawdown        unread (`unread` truthy and not exactly False / None, reason "stale";
                             a flag whose truth value raises reads unread) -> unchecked, reason "view"
                             (cover None = Act Today couldn't be built) -> unchecked, reason "error"
                             (a non-dict cover, or anything raising) -> act_sells (Act Today exits
                             or sells at least one listed name) -> no_sale. Cards never sell.
    `conditional` = tickers with a conditional report-day trim in today's Act Today
    (`act_sell_cover.conditional_trim_tickers(view)`; None / a non-iterable = no claim): a listed
    name with no cover entry that is in it reads "has a conditional trim on ..." (state
    act_sells), never "sells none". With no such name the text is the plain one.
    `hold_line` (G-01: Grow Today adds nothing to the Sharpe card's names) shows only for sharpe,
    only in act_sells / no_sale, and only when names exist. Anything else reads unchecked / "error"."""
    noun = _NOUN.get(rtype, "risk-metric") if isinstance(rtype, str) else "risk-metric"
    try:
        if rtype == "volatility":
            return _result(STATE_NO_RULE, "none", VOLATILITY_TEXT)
        if rtype == "tail_risk":
            return _result(STATE_NO_RULE, "none", TAIL_TEXT)
        if rtype not in ("sharpe", "drawdown"):
            return _result(STATE_UNCHECKED, "error", _UNCHECKED_ERROR.format(noun=noun))
        nm = _dedup_names(names) if isinstance(names, (list, tuple)) else []
        if _is_unread(unread):
            return _result(STATE_UNREAD, "stale", unread_text(noun), nm)
        if cover is None:
            text = (_UNCHECKED_VIEW.format(noun=noun, names=_join(nm)) if nm
                    else _UNCHECKED_VIEW_NO_NAMES.format(noun=noun))
            return _result(STATE_UNCHECKED, "view", text, nm)
        if not isinstance(cover, dict):
            return _result(STATE_UNCHECKED, "error", _UNCHECKED_ERROR.format(noun=noun), nm)
        cond = _cond_names(conditional)
        exits, sells, cond_hit, rest = [], [], [], []
        for n in nm:
            entry = act_sell_cover.cover_for(cover, n)
            if entry is None:
                (cond_hit if n in cond else rest).append(n)
            elif entry.get("exit") is True:
                exits.append(n)
            else:
                sells.append(n)
        lead = SHARPE_LEAD if rtype == "sharpe" else DRAWDOWN_LEAD
        hold = HOLD_LINE.format(names=_join(nm)) if (rtype == "sharpe" and nm) else None
        if exits or sells or cond_hit:
            parts = []
            if exits:
                parts.append(f"exits {_join(exits)}")
            if sells:
                parts.append(f"sells {_join(sells)}")
            if cond_hit:
                parts.append((CONDITIONAL_CLAUSE if len(cond_hit) == 1
                              else CONDITIONAL_CLAUSE_PLURAL).format(names=_join(cond_hit)))
            text = f"{lead} 🏠 Act Today {_join(parts)}"
            if not cond_hit:
                text += " today"
            if rest:
                text += f"; it sells none of {_join(rest)}"
            return _result(STATE_ACT_SELLS, "act", text + ".", nm, hold)
        if nm:
            return _result(STATE_NO_SALE, "none",
                           f"{lead} 🏠 Act Today sells none of {_join(nm)} today.", nm, hold)
        return _result(STATE_NO_SALE, "none", lead, nm, None)
    except Exception:
        return _result(STATE_UNCHECKED, "error", _UNCHECKED_ERROR.format(noun=noun))


def decide_cards(items, cover, *, unread=False, conditional=None) -> dict:
    """{rtype: decision} for the FIRST HIGH / MEDIUM item of each `METRIC_TYPES` type in `items`
    (recs or Home cards, read by `type` / `priority`). A non-list is {}."""
    out: dict = {}
    try:
        if not isinstance(items, (list, tuple)):
            return out
        for it in items:
            if not isinstance(it, dict):
                continue
            rt = it.get("type")
            if rt in METRIC_TYPES and rt not in out and it.get("priority") in _HOT:
                out[rt] = decide_card(rt, card_names(it), cover, unread=unread,
                                         conditional=conditional)
    except Exception:
        pass
    return out


def settle_sharpe_hold(decisions, items, brief_cards) -> dict:
    """`decisions` with the Sharpe card's `hold_line` dropped unless the Brief says the same.

    The "Adds held" line states a G-01 hold, and that hold is built from the Brief's Sharpe
    card (🏠 Home's last build), while 🔗 Risk Analysis recomputes its cards live. So the line
    stays only when the Brief's own HIGH / MEDIUM Sharpe card (`brief_cards` = the Brief's
    `portfolio_tuneup`) lists exactly the same names, in any order, as the first HIGH / MEDIUM
    Sharpe item in `items`; a missing / unreadable Brief list, a missing Sharpe card on either
    side or a different name set drops the line (no claim about a hold the Brief didn't build).
    Returns a new dict (inputs are never mutated); never raises (anything odd drops the line)."""
    try:
        out = dict(decisions) if isinstance(decisions, dict) else {}
        d = out.get("sharpe")
        if not isinstance(d, dict) or d.get("hold_line") is None:
            return out
        agree = False
        live = next((card_names(i) for i in (items if isinstance(items, (list, tuple)) else [])
                     if isinstance(i, dict) and i.get("type") == "sharpe"
                     and i.get("priority") in _HOT), ())
        brief = next((card_names(c) for c in (brief_cards if isinstance(brief_cards, (list, tuple))
                                              else [])
                      if isinstance(c, dict) and c.get("type") == "sharpe"
                      and c.get("priority") in _HOT), None)
        if live and brief is not None and set(live) == set(brief):
            agree = True
        if not agree:
            out["sharpe"] = {**d, "hold_line": None}
        return out
    except Exception:
        out = dict(decisions) if isinstance(decisions, dict) else {}
        d = out.get("sharpe")
        if isinstance(d, dict):
            out["sharpe"] = {**d, "hold_line": None}
        return out


def ok_caption(rec, *, beta_decision=None) -> str | None:
    """The decision line under an OK card (`ok_beta` / `ok_sharpe` / `ok_drawdown`), else None.

    ok_beta carries today's beta decision (`tuneup_decision.decide(...)["text"]`): risk_advisor
    emits ok_beta at exactly `PORTFOLIO_BETA_ELEVATED` while the risk-off trim arms at the same
    beta, so the caption can't claim "no trim" on its own. A missing / malformed
    `beta_decision` reads `UNCHECKED_BETA_TEXT`."""
    try:
        rtype = rec.get("type") if isinstance(rec, dict) else None
        if rtype == "ok_beta":
            text = beta_decision.get("text") if isinstance(beta_decision, dict) else None
            ok = isinstance(text, str) and text.strip()
            if ok and beta_decision.get("state") == STATE_UNREAD:
                return text          # the stale text stands alone: no claim about today's holds
            return OK_BETA_TEXT + (text if ok else UNCHECKED_BETA_TEXT)
        if rtype == "ok_sharpe":
            return OK_SHARPE_TEXT
        if rtype == "ok_drawdown":
            return OK_DRAWDOWN_TEXT
    except Exception:
        pass
    return None


def unmeasured_metrics(port_risk) -> list:
    """The nouns of the metrics `port_risk` couldn't measure, in the order beta, volatility,
    Sharpe, drawdown, tail risk (tail needs both var_95_pct and cvar_95_pct). A metric that is
    None / NaN / missing counts as unmeasured; a non-dict `port_risk` makes all five."""
    out = []
    pr = port_risk if isinstance(port_risk, dict) else {}
    for noun, keys in _MEASURED:
        if any(_num(pr.get(k)) is None for k in keys):
            out.append(noun)
    return out


def _unmeasured_sentence(un, *, lead=True) -> str:
    """With card lines above it, only the unmeasured claim is true (a card does fire), so
    `lead` False drops the "no card fires" half."""
    tail = (f"{_join(un)} couldn't be measured, so there is no decision on "
            f"{'it' if len(un) == 1 else 'them'}.")
    return f"No risk-metric card fires on what was measured; {tail}" if lead else tail


def _str_or_none(v):
    return v if isinstance(v, str) and v.strip() else None


def banner_view(recs, decisions, *, beta_view, port_risk) -> dict:
    """The risk banner -> {"tone": "info" | "warning" | "success", "text"}.

    One line per HIGH / MEDIUM rec of type beta or a `METRIC_TYPES` type, in rec order
    ("- {title}: {decision}"; concentration and every other type are ignored). Beta reads
    `beta_view["decision"]` (+ its `hold_line`, `called_line`); the other types read
    `decisions[type]` (+ the Sharpe `hold_line`); a missing decision reads "this check couldn't
    run". `recs` None (the cards couldn't be built) is info. A metric that couldn't be measured
    never reads as clean: with lines it adds a last line, without lines it is info, and the green
    check needs everything measured."""
    try:
        if not isinstance(recs, (list, tuple)):
            return {"tone": "info", "text": BANNER_OFFLINE_TEXT}
        decisions = decisions if isinstance(decisions, dict) else {}
        bv = beta_view if isinstance(beta_view, dict) else {}
        lines = []
        for r in recs:
            if not isinstance(r, dict) or r.get("priority") not in _HOT:
                continue
            rt = r.get("type")
            if rt != "beta" and rt not in METRIC_TYPES:
                continue
            title = _str_or_none(r.get("title")) or _NOUN[rt]
            if rt == "beta":
                text = _str_or_none(bv.get("decision")) or UNCHECKED_BETA_TEXT
                for extra in (_str_or_none(bv.get("hold_line")), _str_or_none(bv.get("called_line"))):
                    if extra:
                        text += " " + extra
            else:
                d = decisions.get(rt)
                d = d if isinstance(d, dict) else {}
                missing = (VOLATILITY_TEXT if rt == "volatility" else TAIL_TEXT if rt == "tail_risk"
                           else _UNCHECKED_ERROR.format(noun=_NOUN[rt]))
                text = _str_or_none(d.get("text")) or missing
                hold = _str_or_none(d.get("hold_line"))
                if hold:
                    text += " " + hold
            lines.append(f"- {title}: {text}")
        un = unmeasured_metrics(port_risk)
        if lines:
            if un:
                # A blank line first: right after a bullet, CommonMark would read the sentence
                # as a lazy continuation and glue it onto the last card's line.
                lines.append("\n" + _unmeasured_sentence(un, lead=False))
            return {"tone": "warning", "text": BANNER_HEAD + "\n" + "\n".join(lines)}
        if un:
            return {"tone": "info", "text": _unmeasured_sentence(un)}
        return {"tone": "success", "text": BANNER_CLEAN_TEXT}
    except Exception:
        return {"tone": "info", "text": BANNER_OFFLINE_TEXT}


# -- tiles: the bands are the cards' own predicates in risk_advisor (strict > / <) ------------

def beta_tile(beta):
    """(label, delta_color) for the portfolio beta tile, or None when unmeasured. Mirrors the
    beta card: HIGH above the ceiling, MEDIUM above the target, else no card."""
    b = _num(beta)
    if b is None:
        return None
    if b > PORTFOLIO_BETA_CEILING:
        return (f"Above the {PORTFOLIO_BETA_CEILING:.1f} ceiling", "inverse")
    if b > PORTFOLIO_BETA_ELEVATED:
        return (f"Above the {PORTFOLIO_BETA_ELEVATED:.1f} target", "off")
    return (f"At or below the {PORTFOLIO_BETA_ELEVATED:.1f} target", "off")


def vol_tile(vol):
    """(label, "off") for the annualised-volatility tile, or None when unmeasured (a missing
    reading is never "Low")."""
    v = _num(vol)
    if v is None:
        return None
    if v > PORTFOLIO_VOL_HIGH_PCT:
        return (f"Above {PORTFOLIO_VOL_HIGH_PCT:g}%", "off")
    if v > PORTFOLIO_VOL_MEDIUM_PCT:
        return (f"Above {PORTFOLIO_VOL_MEDIUM_PCT:g}%", "off")
    return (f"At or below {PORTFOLIO_VOL_MEDIUM_PCT:g}%", "off")


def sharpe_tile(sharpe):
    """(label, delta_color) for the Sharpe tile, or None when unmeasured."""
    s = _num(sharpe)
    if s is None:
        return None
    if s < SHARPE_HIGH_RISK_MAX:
        return (f"Below {SHARPE_HIGH_RISK_MAX:.1f}", "inverse")
    if s < SHARPE_MEDIUM_RISK_MAX:
        return (f"Below {SHARPE_MEDIUM_RISK_MAX:.1f}", "inverse")
    if s >= SHARPE_STRONG_MIN:
        return (f"{SHARPE_STRONG_MIN:.1f} or above", "normal")
    return (f"{SHARPE_MEDIUM_RISK_MAX:.1f} to {SHARPE_STRONG_MIN:.1f}", "off")


def dd_tile(max_dd):
    """(label, "off") for the max-drawdown tile, or None when unmeasured. A label never starts
    with a sign (st.metric reads a leading "-" as a down arrow)."""
    d = _num(max_dd)
    if d is None:
        return None
    if d < PORTFOLIO_DRAWDOWN_HIGH_MAX:
        return (f"Below {PORTFOLIO_DRAWDOWN_HIGH_MAX:g}%", "off")
    if d < PORTFOLIO_DRAWDOWN_ACTION_MAX:
        return (f"Below {PORTFOLIO_DRAWDOWN_ACTION_MAX:g}%", "off")
    if d > PORTFOLIO_DRAWDOWN_OK_MIN:
        return (f"Shallower than {PORTFOLIO_DRAWDOWN_OK_MIN:g}%", "off")
    return (f"Between {PORTFOLIO_DRAWDOWN_ACTION_MAX:g}% and {PORTFOLIO_DRAWDOWN_OK_MIN:g}%", "off")


ROOT_BADGE_COLOUR = style(WATCH)["color"]


def plan_tile_labels() -> tuple:
    """(High, Elevated, Well Managed) labels for the plan tiles; never the 🔴 Act Now tier
    (a risk card is a watch item, the sale lives on 🏠 Act Today)."""
    w, s = style(WATCH)["icon"], style(STEADY)["icon"]
    return (f"{w} High", f"{w} Elevated", f"{s} Well Managed")


# -- tooltips: bands are formatted from constants.py ------------------------------------------

_DD_HI = abs(PORTFOLIO_DRAWDOWN_HIGH_MAX)

PORTFOLIO_BETA_TIP = (
    "How much your entire portfolio moves relative to the S&P 500.\n\n"
    f"• Above {PORTFOLIO_BETA_ELEVATED:.1f} → the beta card shows, and 📈 Grow Today adds "
    "nothing to the names that drive beta\n"
    f"• Above {PORTFOLIO_BETA_CEILING:.1f} → the card reads HIGH, and 📈 Grow Today also holds "
    f"a buy or add of a name whose own beta is above {TICKER_BETA_CRITICAL:.1f}\n"
    f"• At {PORTFOLIO_BETA_ELEVATED:.1f} or higher in a risk-off market (the S&P 500 below its "
    f"{RISK_OFF_TREND_MA}-day average, or VIX at {RISK_OFF_VIX_LEVEL:g} or higher) → 🏠 Act "
    "Today's risk-off trim is the app's beta sale\n"
    f"• At or below {PORTFOLIO_BETA_ELEVATED:.1f} → no beta hold\n\n"
    "This is a single regression of your whole portfolio's returns vs. SPY — "
    "a different calculation from the \"×\" multiplier on 🏠 Home's fragility "
    "gauge, which is built bottom-up from each position's own beta under a "
    "simulated pullback. The two numbers can legitimately differ."
)

PORTFOLIO_VOL_TIP = (
    "Annualized standard deviation of daily portfolio returns.\n\n"
    f"• Above {PORTFOLIO_VOL_MEDIUM_PCT:g}% → the volatility card shows\n"
    f"• Above {PORTFOLIO_VOL_HIGH_PCT:g}% → the card reads HIGH\n\n"
    "No buy or sale rule reads portfolio volatility: neither 📈 Grow Today nor 🏠 Act Today "
    "has one."
)

PORTFOLIO_CVAR_TIP = (
    "Conditional VaR (Expected Shortfall) — the average loss on the "
    "worst 5% of trading days.\n\n"
    "CVaR is always worse than VaR. The gap between them shows how fat the tail is:\n\n"
    f"• CVaR above {TAIL_RATIO_ACTION_MIN:.1f}× VaR → the tail-risk card shows\n"
    f"• CVaR above {TAIL_RATIO_HIGH_MIN:.1f}× VaR → the card reads HIGH\n\n"
    "No buy or sale rule reads the CVaR / VaR ratio."
)

PORTFOLIO_MAX_DD_TIP = (
    "The worst peak-to-trough decline in portfolio value over the 6-month window.\n\n"
    "Answers: 'What's the worst I've been down at any point?'\n\n"
    f"• 0% to {PORTFOLIO_DRAWDOWN_OK_MIN:g}% → Modest — good risk control or benign market\n"
    f"• {PORTFOLIO_DRAWDOWN_OK_MIN:g}% to {PORTFOLIO_DRAWDOWN_ACTION_MAX:g}% → Normal for a "
    "growth-tilted equity portfolio; no card\n"
    f"• {PORTFOLIO_DRAWDOWN_ACTION_MAX:g}% to {PORTFOLIO_DRAWDOWN_HIGH_MAX:g}% → the drawdown "
    "card shows\n"
    f"• Below {PORTFOLIO_DRAWDOWN_HIGH_MAX:g}% → the card reads HIGH\n\n"
    "A portfolio drawdown sells nothing on its own.\n\n"
    f"Recovery math is asymmetric: a {_DD_HI:g}% drawdown requires "
    f"+{_DD_HI / (1 - _DD_HI / 100):.0f}% just to break even."
)

PORTFOLIO_SHARPE_TIP = (
    "Return above the risk-free rate ÷ standard deviation of returns, for your whole "
    "portfolio.\n\n"
    f"• Below {SHARPE_HIGH_RISK_MAX:.1f} → the Sharpe card reads HIGH\n"
    f"• Below {SHARPE_MEDIUM_RISK_MAX:.1f} → the Sharpe card shows\n"
    f"• {SHARPE_MEDIUM_RISK_MAX:.1f} to {SHARPE_STRONG_MIN:.1f} → no card\n"
    f"• {SHARPE_STRONG_MIN:.1f} or above → no Sharpe hold\n\n"
    "While the card shows, 📈 Grow Today adds nothing to the names it lists. "
    "A low Sharpe sells nothing on its own."
)

PORTFOLIO_SORTINO_TIP = (
    "Like the Sharpe Ratio but only penalises downside volatility "
    "(upside volatility is not a risk — it's a reward).\n\n"
    "No app decision reads it."
)

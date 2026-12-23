"""Gate module: a risk-off trim is netted against the name's logged SELLs in today's sale
window (row RiskOffRepeatsAfterLog, C1; docs/plans/risk-off-repeats.md).

`exit_advisor.assess_risk_off_derisk` is stateless: every build proposed a fresh 25% of
whatever was left, so a trim the owner had already followed was proposed again the same
day (live 2026-12-21: 1 of 6 OKTA shares sold, then "Trim 1 share of OKTA" again). This
module settles that once, for Home's Brief and the 08:00 / 09:45 engine:

  sale_window(today) -> (first, last)
      The ET dates whose SELLs count as "today's": today alone on a trading day; on a
      non-trading day the session before it through today (a Saturday visit counts Friday).
  settle(cards, sold, *, unread, trim_pct) -> (cards_out, done)
      Runs on `assess_risk_off_derisk` output BEFORE `split_subshare` (never via
      `exclude_tickers`, or the next contributor would be promoted: no backfill). base =
      shares held now + shares sold in the window; the day's target is floor(base x
      trim_pct / 100); what is left to sell is the target less what was sold. One or more
      whole shares left = a remainder card; none left = no card and a `done` entry; a sale
      whose count can't be read = no card and a `done` entry with an unknown count. An
      unread journal keeps every card with a conditional rider (`unread_rider`).
  done_text(done) / hold_items(done) / merge_reduce_calls(reduce_calls, hold_items)
      The visible "no further trim today" line, and the hold entries Home merges into its
      reduce-call map so an off-Brief add gate does not read a name trimmed at 10:00 as an
      add at 10:05 (C1b wires them in app.py).
  signature(sold) -> tuple
      A hashable, order-independent memo-key part for the sold-share map.

Owner answers 2026-12-22: Q1 net every same-day SELL in whole shares, whatever its reason
(a non-trading day counts the session before it); Q3 an unread trade journal keeps the card
as a conditional ("If you already sold T today, skip this trim ..."). No journal given and
no unread flag = the old behaviour (the SoldTodayLeak rule).

Pure: no streamlit, no I/O; never raises (a card it can't read is left unchanged); inputs
are never mutated (copies are returned). Callers wrap `settle` in a try and keep the
unsettled cards on any exception.
"""
from __future__ import annotations

import math
from datetime import date

from stock_analyzer import data
from stock_analyzer import sold_today as _sold_today_mod
from stock_analyzer.constants import RISK_OFF_TRIM_PCT
from stock_analyzer.util import get_or_offline
from stock_analyzer.trim_sizing import fmt_shares

HOLD_KIND = "risk_off_done"
HOLD_ACTION = "TRIM — Risk-Off (done today)"
# FixedPctTrimRepeatsAfterLog C1: the hold kind `fixed_trim_session` gives a name whose fixed-percent
# trim (deterioration / profit-lock) today's sales cover. Defined here, imported there, so
# `is_hold_item` needs no import of that module (it imports this one).
FIXED_TRIM_HOLD_KIND = "fixed_trim_done"
# C2 carry-the-rest: a card `risk_off_pace` carried over from an earlier session's part-followed trim
# holds {"anchor": the session the trim began, "target": its whole-share size, "sold_before":
# shares sold on earlier sessions}; `settle` nets today's sale against what is left of it.
CARRY_KEY = "risk_off_carry"

_EPS = 1e-9   # float noise guard on the remaining-shares floor; not a policy value

# One voice per name (SellSignalEitherOr fix round 2): a done / held line's "Hold the rest." must not sit
# beside an Act Today card that says "if it hasn't reported yet, sell ...". The ONE pointer sentence
# lives here (the lowest module `fixed_trim_session`, `risk_off_pace` and `sell_signal_trim` all import).
HOLD_TAIL = "Hold the rest."
CARD_SAYS = "Its Act Today card says what to do with the rest of {t} before its report."


def point_at_card(line, t) -> str:
    """`line` with its "Hold the rest." replaced by the pointer sentence, or the pointer appended
    when the line has no hold tail (the "other sale stands" variant already replaced it)."""
    s = str(line)
    says = CARD_SAYS.format(t=t)
    return s.replace(HOLD_TAIL, says, 1) if HOLD_TAIL in s else f"{s} {says}"


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _plural(n, one: str, many: str) -> str:
    return one if n == 1 else many


TODAY = "today"
SINCE_LAST_SESSION = "since the last session"


def _fmt_date(d) -> str:
    return f"{d:%a %b} {d.day}"


def carry_clause(ticker: str, remaining: int, anchor, target, sold_total, *,
                 trim_pct: float = RISK_OFF_TRIM_PCT, today_sold=None, when: str = TODAY) -> str:
    """The directive of a carried trim: what is left of an earlier session's risk-off trim.
    `today_sold` (C1's same-session sale) adds ", {n} today" after the total sold so far."""
    t = int(target)
    tail = (f", {fmt_shares(today_sold)} {when}" if today_sold is not None else "")
    return (f"Trim {remaining} more {_plural(remaining, 'share', 'shares')} of {ticker}: the rest "
            f"of the {trim_pct:.0f}% risk-off trim of {_fmt_date(anchor)} "
            f"({t} {_plural(t, 'share', 'shares')}; you have sold {fmt_shares(sold_total)} of "
            f"them{tail}).")


def _carry_of(c):
    """The valid CARRY_KEY dict of a card (anchor a date, target >= 1, sold_before a number), or
    None."""
    cr = c.get(CARRY_KEY) if isinstance(c, dict) else None
    if not isinstance(cr, dict):
        return None
    tgt, sb = _num(cr.get("target")), _num(cr.get("sold_before"))
    if not isinstance(cr.get("anchor"), date) or tgt is None or tgt < 1 or sb is None or sb < 0:
        return None
    return {"anchor": cr["anchor"], "target": int(tgt), "sold_before": sb}


def sale_window(today: date) -> tuple:
    """(first, last) ET dates whose SELLs count as today's. See module doc."""
    if data.is_trading_day(today):
        return today, today
    return data.previous_trading_day(today), today


def when_word(today=None) -> str:
    """"today" on a trading day (or when no date is given); "since the last session" on a
    weekend or holiday, where `sale_window` counts the session before it (a line that says
    "you sold ... today" would be wrong there). Never raises."""
    try:
        if isinstance(today, date) and not data.is_trading_day(today):
            return SINCE_LAST_SESSION
    except Exception:
        pass
    return TODAY


def unread_rider(ticker: str, when: str = TODAY) -> str:
    if when != TODAY:
        return (f"If you already sold {ticker} {when}, skip this trim: the trim is done "
                "(the trade journal couldn't be read to check).")
    return (f"If you already sold {ticker} today, skip this trim: today's trim is done "
            "(the trade journal couldn't be read to check).")


def remainder_clause(ticker: str, remaining: int, sold: float,
                     trim_pct: float = RISK_OFF_TRIM_PCT, when: str = TODAY) -> str:
    own = "today's" if when == TODAY else "the"
    return (f"Trim {remaining} more {_plural(remaining, 'share', 'shares')} of {ticker}: "
            f"the rest of {own} {trim_pct:.0f}% risk-off trim "
            f"(you already sold {fmt_shares(sold)} {_plural(sold, 'share', 'shares')} "
            f"of {ticker} {when}).")


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def settle(cards, sold, *, unread: bool = False, trim_pct: float = RISK_OFF_TRIM_PCT,
           when: str = TODAY) -> tuple:
    """(cards_out, done). See module doc. Copies are returned; inputs are not mutated."""
    src = list(cards) if isinstance(cards, (list, tuple)) else []
    out: list = []
    done: list = []
    for c in src:
        if not isinstance(c, dict):
            out.append(c)
            continue
        new = dict(c)
        t = _norm(c.get("ticker"))
        if not t:
            out.append(new)
            continue
        if unread:
            base_dir = str(c.get("directive") or "").strip()
            new["directive"] = f"{base_dir} {unread_rider(t, when)}".strip()
            out.append(new)
            continue
        if not isinstance(sold, dict) or t not in sold:
            out.append(new)
            continue
        s = sold[t]
        carry = _carry_of(c)
        if carry is not None:
            # C2: the card is what is left of an earlier session's trim; net today's sale against it
            ref = {"anchor": carry["anchor"], "target": carry["target"]}
            if s is None:
                done.append({"ticker": t, "sold": None, "carry": ref})
                continue
            s = _num(s)
            if s is None or s <= 0 or s < 1:
                out.append(new)
                continue
            k = int(math.floor(carry["target"] - carry["sold_before"] - s + _EPS))
            if k >= 1:
                new["trim_shares"] = k
                new["directive"] = carry_clause(
                    t, k, carry["anchor"], carry["target"], carry["sold_before"] + s,
                    trim_pct=trim_pct, today_sold=s, when=when)
                out.append(new)
            else:
                done.append({"ticker": t, "sold": s, "carry": ref})
            continue
        if s is None:
            done.append({"ticker": t, "sold": None})
            continue
        s = _num(s)
        held = _num(c.get("position_shares"))
        if s is None or s <= 0 or held is None or held <= 0:
            out.append(new)   # nothing readable to net against: leave the card as built
            continue
        if s < 1:
            # A sale under one whole share does not count toward a whole-share trim: it would
            # wipe the card and the done line would claim "0.01 shares cover the 25% trim".
            out.append(new)
            continue
        target = math.floor((held + s) * trim_pct / 100.0)
        remaining = int(math.floor(target - s + _EPS))
        if remaining >= 1:
            new["trim_shares"] = remaining
            new["directive"] = remainder_clause(t, remaining, s, trim_pct, when)
            out.append(new)
        else:
            done.append({"ticker": t, "sold": s})
    return out, done


def _carried_done_line(t: str, s, carry, trim_pct: float, when: str) -> str:
    """Done line for a carried trim the sale `s` finished."""
    when_txt = f"{_fmt_date(carry['anchor'])}"
    if when != TODAY:
        return (f"Risk-off de-risk: no further trim on {t}: the {fmt_shares(s)} "
                f"{_plural(s, 'share', 'shares')} you sold {when} "
                f"{_plural(s, 'finishes', 'finish')} the {trim_pct:.0f}% risk-off trim of "
                f"{when_txt}. Hold the rest.")
    return (f"Risk-off de-risk: no further trim on {t} today: the {fmt_shares(s)} "
            f"{_plural(s, 'share you sold today finishes', 'shares you sold today finish')} "
            f"the {trim_pct:.0f}% risk-off trim of {when_txt}. Hold the rest.")


def _one_name_line(t: str, s, trim_pct: float, when: str = TODAY, carry=None) -> str:
    if carry is not None and s is not None and _num(s) is not None:
        return _carried_done_line(t, _num(s), carry, trim_pct, when)
    if when != TODAY:
        if s is None:
            return (f"Risk-off de-risk: no further trim on {t}: you sold {t} {when} "
                    "(the share count couldn't be read). Hold the rest.")
        return (f"Risk-off de-risk: no further trim on {t}: the {fmt_shares(s)} "
                f"{_plural(s, 'share you sold', 'shares you sold')} {when} "
                f"{_plural(s, 'covers', 'cover')} the {trim_pct:.0f}% trim. Hold the rest.")
    if s is None:
        return (f"Risk-off de-risk: no further trim on {t} today: you sold {t} today "
                "(the share count couldn't be read). Hold the rest.")
    return (f"Risk-off de-risk: no further trim on {t} today: the {fmt_shares(s)} "
            f"{_plural(s, 'share you sold today covers', 'shares you sold today cover')} "
            f"today's {trim_pct:.0f}% trim. Hold the rest.")


def done_text(done, trim_pct: float = RISK_OFF_TRIM_PCT, when: str = TODAY):
    """The visible "no further trim today" line, or None when nothing is done."""
    items = [d for d in (done or []) if isinstance(d, dict) and d.get("ticker")]
    if not items:
        return None
    carried = [d for d in items if isinstance(d.get("carry"), dict)
               and _num(d.get("sold")) is not None]
    if carried and len(items) > 1:
        # a carried name keeps its own sentence (it names the trim it finished); the rest join
        plain = [d for d in items if d not in carried]
        parts = [done_text(plain, trim_pct, when)] if plain else []
        parts += [_one_name_line(d["ticker"], d.get("sold"), trim_pct, when, d["carry"])
                  for d in carried]
        return " ".join(p for p in parts if p)
    if len(items) == 1:
        return _one_name_line(items[0]["ticker"], items[0].get("sold"), trim_pct, when,
                              items[0].get("carry"))
    names = ", ".join(str(d["ticker"]) for d in items)
    if when != TODAY:
        return (f"Risk-off de-risk: no further trim on {names}: the sales {when} cover "
                f"each one's {trim_pct:.0f}% trim. Hold the rest.")
    return (f"Risk-off de-risk: no further trim on {names} today: today's sales cover "
            f"each one's {trim_pct:.0f}% trim. Hold the rest.")


def hold_items(done, trim_pct: float = RISK_OFF_TRIM_PCT, when: str = TODAY) -> list:
    """One hold entry per done name, shaped like a `decision_bucket.reduce_call_items`
    value (`ticker` / `kind` / `action` / `directive`; `action` a string, as on the card)."""
    out = []
    for d in (done or []):
        if isinstance(d, dict) and d.get("ticker"):
            t = d["ticker"]
            out.append({"ticker": t, "kind": HOLD_KIND, "action": HOLD_ACTION,
                        "directive": _one_name_line(t, d.get("sold"), trim_pct, when,
                                                    d.get("carry"))})
    return out


def merge_reduce_calls(reduce_calls, items):
    """A NEW reduce-call map with each hold item added for a ticker that has no entry yet.
    None stays None (the offline sentinel); an existing entry is never overwritten."""
    if not isinstance(reduce_calls, dict):
        return None
    merged = dict(reduce_calls)
    for it in (items or []):
        t = _norm(it.get("ticker")) if isinstance(it, dict) else ""
        if t and t not in merged:
            merged[t] = it
    return merged


def memo_term(trades_df, today) -> tuple:
    """The sold-share memo-key part for Home's synth signature: `signature` of the shares sold
    in today's sale window. Never raises: any failure is the fixed ("err",) sentinel."""
    try:
        return signature(_sold_today_mod.net_shares_sold_between(trades_df, *sale_window(today)))
    except Exception:
        return ("err",)


def signature(sold) -> tuple:
    """Hashable, order-independent memo-key part; None (journal unread) -> ("unread",)."""
    if not isinstance(sold, dict):
        return ("unread",)
    return tuple(sorted((str(k), None if v is None else round(float(v), 6))
                        for k, v in sold.items()))


# ── C1b: consumers of the hold entries and the Risk Analysis pointer ────────────────────

def is_hold_item(item) -> bool:
    """True for a `hold_items` entry (a name whose trim today's sales already cover): a risk-off
    one, or a fixed-percent trim's (`fixed_trim_session`)."""
    return isinstance(item, dict) and item.get("kind") in (HOLD_KIND, FIXED_TRIM_HOLD_KIND)


def active_reduce_call(reduce_calls, ticker):
    """The `_reduce_calls` entry for `ticker` only when it is a real reduce / exit call, else None.
    A hold entry (the trim is done or held) is no call; neither is a missing name, a None entry,
    a blank ticker or an unreadable (non-dict) map. The ticker is folded (strip + upper) to match
    the upper-case map keys; a non-dict, non-None legacy entry counts as a call. Never raises."""
    if not isinstance(reduce_calls, dict):
        return None
    key = _norm(ticker)
    if not key:
        return None
    entry = reduce_calls.get(key)
    if entry is None or is_hold_item(entry):
        return None
    return entry


def split_calls(reduce_calls) -> tuple:
    """(active, done) from a `_reduce_calls` map: `active` the entries that are real reduce /
    exit calls, `done` the hold entries, both NEW dicts. None (offline) -> (None, {}), so a
    caller keeps its "not checked" branch."""
    if not isinstance(reduce_calls, dict):
        return None, {}
    active = {k: v for k, v in reduce_calls.items() if not is_hold_item(v)}
    done = {k: v for k, v in reduce_calls.items() if is_hold_item(v)}
    return active, done


def split_names(names, reduce_calls) -> tuple:
    """(active_names, done_names) for a list of tickers against a `_reduce_calls` map; order
    kept. A name that is not a hold entry (or an unreadable map) counts as active."""
    _, done = split_calls(reduce_calls)
    done_keys = {_norm(k) for k in done}
    act, dn = [], []
    for n in (names or []):
        (dn if _norm(n) in done_keys else act).append(n)
    return act, dn


def add_pause_text(tickers, today=None) -> str:
    """The neutral line for names whose add is paused because a trim is done or held (a risk-off C1
    done name, a C2 name held across sessions, or a fixed-percent trim today's sales cover): one
    text true for all, on any day. `today` is kept for the callers' signature and is unused."""
    names = ", ".join(str(t) for t in tickers)
    return f"No add on {names} today: the trim is done and the rest is held."


def done_directive(item):
    """A hold entry's own done line, or None for any other item."""
    if is_hold_item(item):
        d = item.get("directive")
        return d if isinstance(d, str) and d else None
    return None


_PTR_NONE = "No de-risk call here: open 🏠 Home to build today's Act Today."
_PTR_STALE = ("No de-risk call here: a trade was logged since 🏠 Home built today's Act Today; "
              "open 🏠 Home to rebuild it.")
_PTR_UNCHECKED = "🏠 Act Today's de-risk check couldn't run today: open 🏠 Home to rebuild it."
_PTR_QUIET = "No risk-off trim on 🏠 Act Today today."


def posture_pointer(brief, built_date=None, today=None, brief_epoch=None, epoch=None) -> tuple:
    """`(level, text)` for 🔗 Risk Analysis's armed-posture line: Home's Brief decision,
    relayed. `level` is "warning" when Act Today trims names today, else "info".

    A missing / offline / non-dict Brief, or one built on another day (`built_date` and
    `today` both given and different), says it has no call here. A Brief built before a
    trade was logged (`brief_epoch` and `epoch` both given and different) says to rebuild it.
    One or more
    `risk_off_derisk` cards -> they are named, plus the done line when set. No card ->
    the done line, else (when the Brief's de-risk check couldn't run: `risk_off_unchecked`
    set) the couldn't-run line, else the sub-share line, else "no risk-off trim today"."""
    from stock_analyzer.act_today_view import is_offline_brief
    if (not isinstance(brief, dict) or is_offline_brief(brief)
            or (built_date is not None and today is not None and built_date != today)):
        return "info", _PTR_NONE
    if brief_epoch is not None and epoch is not None and brief_epoch != epoch:
        return "info", _PTR_STALE
    cards = get_or_offline(brief, "act_today")
    if not isinstance(cards, list):
        return "info", _PTR_NONE   # None / junk = couldn't check: never "No risk-off trim"
    names = []
    for c in cards:
        if isinstance(c, dict) and c.get("kind") == "risk_off_derisk":
            t = _norm(c.get("ticker"))
            if t and t not in names:
                names.append(t)
    done = brief.get("risk_off_done")
    done = done if isinstance(done, str) and done else None
    if names:
        text = (f"🏠 Act Today trims {', '.join(names)} today (risk-off de-risk: your "
                "highest-beta names); each card has the size.")
        return "warning", (text + " " + done) if done else text
    if done:
        return "info", done
    if get_or_offline(brief, "risk_off_unchecked") is not None:
        return "info", _PTR_UNCHECKED   # the check didn't run: never the quiet line
    sub = brief.get("risk_off_subshare")
    if isinstance(sub, str) and sub:
        return "info", sub
    return "info", _PTR_QUIET

"""Gate module: fold a larger same-name Review trim into the Act Today card
(BriefSkipSizeBlind Batch 2, docs/plans/brief-skip-size-blind-b1b2-spec.md).

`daily_briefing._review_list` used to skip every Review trim on a name that carried any
Act reduce card, so a SMALLER Act sell (the deterioration trim's 25% floor, or an
unsized "Reduce or exit" sell signal) silently hid a LARGER Review trim on the same name
(profit-lock, earnings-week, weak-large). Now the Review sections build those cards for
a name under a PARTIAL reduce (`PARTIAL_REDUCE_KINDS`), tag them with `FOLD_KEY`, and
this module settles them once, before the U6 merge (`brief_trim_merge`):

  fold(items, act_today, extra_candidates=None) -> (items_out, payloads)
  act_item_for(act_today, ticker)               -> the Act dict a payload belongs on
  apply_payload(act_item, payload)               -> grows that card's `min_trim`
  fold_with_riders(items, act_today, extra)      -> (items_out, payloads, riders)
  apply_rider(act_item, rider)                   -> writes `earnings_rider` on the Act card
  fold_full(items, act_today, extra)             -> (items_out, payloads, riders, covers)
  apply_covers_book(act_item)                    -> writes `covers_book = True` on the Act card
  rider_lines(act_item)                          -> (earnings line | None, flag line | None)
  strip_carriers(items)                          -> drops the `_fold_*` keys
  shows_journal_context(item)                    -> bool (app.py: 📒 journal block)

A subject is a name with a tagged Review card OR an `extra_candidates` entry (the
deterioration TRIM floor `_act_today` drops under a Sell, Q7), so a Sell that sits
beside a deterioration TRIM is sized at the floor even with no other Review trim.

THE SHAPE: per subject T the winner is the candidate that sells the MOST shares (ties by
`_RANK`: profit-lock, weak-large, earnings, then the deterioration floor). When the Act
card's own count (`trim_shares` of a `deterioration_trim` or, SellSignalEitherOr, a `sell_signal`)
is smaller than the winner, the Act card gains `min_trim` = the winner's size and its
directive / why gain a tail (the share count stays: the card already prints "n of m
shares" and the 📒 button needs it). T's tagged Review cards then read exactly as they
did when the Review sections skipped the name: a profit-lock card becomes the stop-only
card with the under-reduce why, and a tagged earnings / weak-large trim or Watch is
dropped. So one sell card per name, selling the largest size.

Full exits (`stop_breach`, `deterioration_exit`) are never tagged: the Review sections
skip / stop-only them exactly as before. A `risk` card (its ticker is an attribution),
`critical_news` and `premortem_triggered` never make a name a subject; `act_item_for`
never picks a premortem card (the old `_first_act` could, which lost the size).

THE FAIL DIRECTIONS (every sell stays visible, the Act card is never made smaller):
no partial Act card on T, an invalid candidate count (not an int >= 1), or a tagged
lock / stop card without a usable `_u6_tighten` carrier -> T's tagged cards are left AS
BUILT beside the Act card and T gets no payload. A missing text carrier (score, label,
gap, P&L, drawdown) drops only that reason's first why sentence, never prints "nan" /
"None". A raising `fold` is caught by the caller, which strips the carriers and keeps
every card.

THE EARNINGS RIDER (R4 C7, EarnCardDroppedUnderCover): the dropped tagged earnings card
(a trim or a Watch) used to take its Trigger line and its `revision_flag_line` with it,
leaving nothing on the Act card. `fold_with_riders` also returns, per subject, a rider
`{label, trigger, revision_flag_line}` (a missing part is left out) taken from that card,
and `apply_rider` writes it on the Act dict as `earnings_rider`. The Trigger is ALWAYS the
no-re-entry variant (`_u6_trigger_trimmed_no_reentry`): the kept card is a sale (a Sell
signal or a deterioration trim, both of which say the name is weakening), so a "re-enter
post-print if composite holds" clause would ask to buy back what the card sells. A carrier
that is missing leaves the Trigger out, never the re-entry variant and never the Watch
variant ("no pre-event action needed" would contradict the sale). A full exit is never a
subject, so it never gets a rider. `fold` keeps its (items, payloads) return.

A6 C1c (flags `stale_withhold` reads): the two stop-card rewrites above (the lock card becoming
the stop-only card, and a tagged TIGHTEN_ONLY reworded) carry `action["under_reduce"] = True`,
since both now say "Today's Brief already says to reduce T". `fold_full` also returns `covers`,
the subjects whose Act card was settled with a book-rule candidate (a `reason_key` other than
lock / deterioration_floor) whether or not a payload was produced; `apply_covers_book` writes
`covers_book = True` on that Act card (in place, like `apply_payload` / `apply_rider`).

Pure: no streamlit, no I/O, `items` / `act_today` are never mutated by `fold` (only
`apply_payload` / `apply_rider` write, onto the one Act dict they are handed). No `$`,
`**` in any text.
"""
from __future__ import annotations

import math
import re

from stock_analyzer import act_sell_cover
from stock_analyzer import fixed_trim_session
from stock_analyzer.constants import (
    DETERIORATION_TRIM_SUGGESTED_PCT,
    LARGE_POSITION_WEIGHT_PCT,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    STOP_PROFIT_LOCK_TRIM_PCT,
    WEAK_CONVICTION_SCORE,
    WEAK_LARGE_TRIM_TO_PCT,
)
from stock_analyzer.decision_bucket import _ticker
from stock_analyzer import trim_landing
from stock_analyzer import report_window
from stock_analyzer.score_text import composite_score_text
from stock_analyzer.text_fmt import share_word

FOLD_KEY = "_fold_subject"          # set by _review_list on a tagged card (value = upper ticker)
_FOLD_PREFIX = "_fold_"             # every fold carrier key starts with this; fold() strips them all
PARTIAL_REDUCE_KINDS = frozenset({"deterioration_trim", "sell_signal"})
# Tie order: U6's order (A4 C3b-1: the single-name concentration trim after earnings), with the
# deterioration floor last.
_RANK = {"lock": 0, "weak_large": 1, "earnings": 2, "concentration": 3, "deterioration_floor": 4}

# Candidates sized from the name's own data; any other reason is a book rule (A6 C1c covers_book).
_NAME_SIZED_REASONS = ("lock", "deterioration_floor")

_PAYLOAD_KEYS = ("trim_shares", "trim_dollars", "from_weight", "target_weight", "reason_key")

RIDER_KEY = "earnings_rider"        # written on the Act card by `apply_rider`
# The deterioration trim's directive without its own size clause (built beside the full
# directive in daily_briefing._act_today); `apply_payload` starts from it once the card grows.
FOLDED_DIRECTIVE_KEY = "directive_folded"
_RIDER_PARTS = ("label", "trigger", "revision_flag_line")
# B-F F1: the "if you already sold" rider of a fixed-percent trim, read for its ticker and window
_OWN_RIDER = re.compile(r"^If you already sold (\S+) (.+?), (?:skip this|count those)")
# the leg-scoped rider a holdings-netted winner leaves when a "sell M more" leg survives on a card
# whose journal couldn't be read: M is the Sell signal's 50% of the CURRENT shares, not netted
_LEG_RIDER = ("If you already sold {t} {when}, take those shares off the {m} more {sw} (sell none "
              "of them if you already sold {m} or more): the trade journal couldn't be read to "
              "check.")
# The earnings card's Trigger carrier (daily_briefing._review_list; brief_trim_merge reads
# it too): the "covered by today's trim" wording WITHOUT the "re-enter post-print" clause.
# The rider never reads the re-entry carrier (`_u6_trigger_trimmed`): its card is a sale.
_TRIG_NO_REENTRY = "_u6_trigger_trimmed_no_reentry"


def _finite(x) -> bool:
    if isinstance(x, bool):
        return False
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _sh(n) -> str:
    return f"{n} {share_word(n)}"


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _action(item) -> dict | None:
    a = item.get("action") if isinstance(item, dict) else None
    return a if isinstance(a, dict) else None


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _strip_one(item: dict) -> dict:
    out = {k: v for k, v in item.items()
           if not (isinstance(k, str) and k.startswith(_FOLD_PREFIX))}
    a = out.get("action")
    if isinstance(a, dict):
        out["action"] = dict(a)
    return out


def strip_carriers(items) -> list:
    """`items` with every `_fold_*` key removed (copies; non-dicts pass through)."""
    return [_strip_one(it) if isinstance(it, dict) else it for it in (items or [])]


def act_item_for(act_today, ticker):
    """The FIRST Act item on `ticker` whose kind is a partial reduce, else None.

    A `premortem_triggered` / `critical_news` / `risk` card with the same ticker is never
    chosen, so the size can't land on a card that does not sell."""
    want = _norm(ticker)
    if not want:
        return None
    for a in (act_today or []):
        if (isinstance(a, dict) and a.get("kind") in PARTIAL_REDUCE_KINDS
                and _ticker(a) == want
                and not report_window.is_conditional_trim(a)):   # a conditional-only card sells nothing
            return a
    return None


def _usable_tighten(item) -> dict | None:
    tg = item.get("_u6_tighten")
    if isinstance(tg, dict) and "new_stop" in tg and isinstance(tg.get("why"), str):
        return tg
    return None


def _candidate_from_item(item) -> dict | None:
    """A candidate dict for a tagged sized Review trim, None for any other tagged card."""
    a = _action(item)
    if a is None:
        return None
    t = a.get("type")
    if t == "TRIM_AND_TIGHTEN":
        w = item.get("weight")
        return {
            "reason_key": "lock", "trim_shares": a.get("trim_shares"),
            "trim_dollars": a.get("trim_dollars"),
            "from_weight": w if _finite(w) else None, "target_weight": None,
            "_gap": item.get("_fold_gap"), "_pnl": item.get("_fold_pnl"),
            "_sort": str(item.get("headline") or ""),
            # FixedPctTrimRepeatsAfterLog C1: a profit-lock card that is the REST of today's trim
            # (shares already sold, and the window word); absent = the trim as built.
            "_rest": item.get("_u6_lock_rest"), "_rest_when": item.get("_u6_lock_rest_when"),
            # B-F (FixedFloorUnreadNoRider): the lock card's own UNREAD rider (the journal couldn't
            # be read); it is lost with the Review card's why, so the payload carries it.
            "_rider": item.get(fixed_trim_session.RIDER_KEY),
        }
    if t == "TRIM_TO_TARGET" and a.get("reason_key") in ("earnings", "weak_large", "concentration"):
        return {
            "reason_key": a["reason_key"], "trim_shares": a.get("trim_shares"),
            "trim_dollars": a.get("trim_dollars"),
            "from_weight": a.get("from_weight"), "target_weight": a.get("target_weight"),
            "landing_weight": a.get("landing_weight"),      # R4 C8; None on a legacy dict
            "_report": a.get("report_state"),               # #25: "open" / "maybe" on a report day
            "_label": item.get("_fold_label"), "_score": item.get("_u6_score"),
            "_has_score": "_u6_score" in item,
            "_sort": str(item.get("headline") or ""),
        }
    return None


def _win_key(c):
    return (-c["trim_shares"], _RANK[c["reason_key"]], c.get("_sort", ""))


def _move_text(from_w, target, landing=None) -> str:
    """"12.0% → 10.0%" when both are known, else a lighter phrase (no "nan"). A known
    `landing` that shows a different 0.1 than the target reads "12.4% → ≈9.3% (target
    8.0%)" (R4 C8; `trim_landing.move_text` is the one decision shared with app.py)."""
    if _finite(from_w) and _finite(target):
        return trim_landing.move_text(from_w, target, landing)
    if _finite(target):
        return f"to {float(target):.1f}%"
    return ""


def _rest_of(c: dict):
    """(own word, "more") when the candidate is the REST of today's fixed-percent trim (a lock card
    or a deterioration floor sized after a logged sale), else None. Same carriers `daily_briefing`
    sets; no carrier = the text as built."""
    rk = c.get("reason_key")
    if rk == "lock":
        sold, when = c.get("_rest"), c.get("_rest_when")
    elif rk == "deterioration_floor":
        sold, when = c.get("_fold_rest_sold"), c.get("_fold_rest_when")
    else:
        return None
    if not _finite(sold):
        return None
    return fixed_trim_session.own_word(when)


def _directive_tail(c: dict) -> str:
    n = c["trim_shares"]
    rk = c["reason_key"]
    _own = _rest_of(c)
    if _own is not None:
        more = f"{n} more {share_word(n)}"
        if rk == "lock":
            return (f" At minimum, sell {more} (the rest of {_own} "
                    f"{STOP_PROFIT_LOCK_TRIM_PCT:.0f}% profit-lock trim) to lock part of the gain.")
        return (f" At minimum, trim {more} (the rest of {_own} "
                f"{DETERIORATION_TRIM_SUGGESTED_PCT:.0f}% deterioration trim) into the weakness.")
    if rk == "earnings":
        mv = _move_text(c.get("from_weight"), c.get("target_weight"), c.get("landing_weight"))
        lead = f" At minimum, trim {mv}" if mv else " At minimum, trim"
        # #25 report day: an after-close reporter reads "before today's close"; a report of
        # unknown timing is a condition (the same sentence the Playbook and the card use).
        if c.get("_report") == report_window.MAYBE:
            act = f"{lead.strip()[:1].lower()}{lead.strip()[1:]} before the report ({_sh(n)})"
            return " " + report_window.conditional_trim_text(act)
        if c.get("_report") == report_window.OPEN:
            return f"{lead} {report_window.deadline_text({'state': c.get('_report')})} ({_sh(n)})."
        return f"{lead} before the earnings report ({_sh(n)})."
    if rk == "weak_large":
        mv = _move_text(c.get("from_weight"), WEAK_LARGE_TRIM_TO_PCT, c.get("landing_weight"))
        return f" At minimum, trim {mv} ({_sh(n)})."
    if rk == "concentration":
        mv = _move_text(c.get("from_weight"), c.get("target_weight"), c.get("landing_weight"))
        return f" At minimum, trim {mv} ({_sh(n)})."
    if rk == "lock":
        return (f" At minimum, sell {STOP_PROFIT_LOCK_TRIM_PCT:.0f}% of the position "
                f"({_sh(n)}) to lock part of the gain.")
    return (f" At minimum, trim about {DETERIORATION_TRIM_SUGGESTED_PCT:.0f}% of the "
            f"position ({_sh(n)}) into the weakness.")


def _first_sentence(c: dict) -> str:
    """The winner's own why sentence, "" when a carrier it needs is missing."""
    rk = c["reason_key"]
    if rk == "weak_large":
        if (not c.get("_has_score") or not _finite(c.get("from_weight"))
                or composite_score_text(c.get("_score"), WEAK_CONVICTION_SCORE) == "n/a"):
            return ""
        return (f" Also a large weak holding: weight {float(c['from_weight']):.1f}% ≥ "
                f"{LARGE_POSITION_WEIGHT_PCT:.0f}% with score "
                f"{composite_score_text(c['_score'], WEAK_CONVICTION_SCORE)} < "
                f"{WEAK_CONVICTION_SCORE}.")
    if rk == "earnings":
        label = c.get("_label")
        if (not isinstance(label, str) or not label.strip()
                or not _finite(c.get("from_weight")) or not _finite(c.get("target_weight"))):
            return ""
        _mv = _move_text(c['from_weight'], c['target_weight'], c.get('landing_weight'))
        if c.get("_report") == report_window.MAYBE:
            return (f" Earnings {label}: if it hasn't reported yet, the earnings-week rule "
                    f"trims {_mv} before the report.")
        _dl = report_window.deadline_text({"state": c.get("_report")})
        return f" Earnings {label}: the earnings-week rule trims {_mv} {_dl}."
    if rk == "concentration":
        if not _finite(c.get("from_weight")):
            return ""
        return (f" Also over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% single-name trim trigger at "
                f"{float(c['from_weight']):.1f}%.")
    if rk == "lock":
        if not _finite(c.get("_gap")) or not _finite(c.get("_pnl")):
            return ""
        return (f" The stop is {float(c['_gap']):.1f}% away with P&L "
                f"{float(c['_pnl']):+.1f}%, so part of the gain is locked first.")
    dd = c.get("_fold_dd")
    if not _finite(dd):
        return ""
    return (f" It is also deteriorating: down {float(dd):.1f}% from its peak and below "
            "its trend, so the deterioration rule's trim floor applies.")


def _cover_text(c: dict) -> str:
    n = _sh(c["trim_shares"])
    rk = c["reason_key"]
    _own = _rest_of(c)
    if _own is not None:
        if rk == "lock":
            return f"the rest of {_own} {STOP_PROFIT_LOCK_TRIM_PCT:.0f}% profit-lock trim ({n})"
        return f"the rest of {_own} {DETERIORATION_TRIM_SUGGESTED_PCT:.0f}% deterioration trim ({n})"
    if rk == "lock":
        return f"the profit-lock trim of {STOP_PROFIT_LOCK_TRIM_PCT:.0f}% of the position ({n})"
    if rk == "weak_large":
        tg = c.get("target_weight")
        tg = tg if _finite(tg) else WEAK_LARGE_TRIM_TO_PCT
        return f"the low-score trim to {float(tg):.1f}% ({n})"
    if rk == "concentration":
        tg = c.get("target_weight")
        tg = tg if _finite(tg) else SINGLE_NAME_CEILING
        return f"the single-name trim to {float(tg):.1f}% ({n})"
    if rk == "earnings":
        tg = c.get("target_weight")
        _cond = (", which applies only if it hasn't reported yet"
                 if c.get("_report") == report_window.MAYBE else "")
        if _finite(tg):
            return f"the earnings-week trim to {float(tg):.1f}% ({n}){_cond}"
        return f"the earnings-week trim ({n}){_cond}"
    return f"the deterioration trim floor ({n})"


def _why_tail(winner: dict, losers: list[dict]) -> str:
    out = _first_sentence(winner)
    if losers:
        n = winner["trim_shares"]
        these = "this" if n == 1 else "these"
        ordered = sorted(losers, key=_win_key_rank)
        out += (f" This also covers {_join([_cover_text(c) for c in ordered])}; none of "
                f"them sells more than {these} {_sh(n)}.")
    return out


def _win_key_rank(c):
    return (_RANK[c["reason_key"]], c.get("_sort", ""))


def _settle_subject(group: list, extra: list, act_item: dict | None):
    """(payload | None, covers_book) for one subject, or None to leave the subject as built
    (fail-safe: see the module doc). A payload of None = the Act card already sells at
    least the largest candidate (or there is no candidate). `covers_book` (A6 C1c) is True
    when a settled candidate's `reason_key` is not "lock" / "deterioration_floor", so a
    book rule's trim now stands on the Act card's sale."""
    if act_item is None:
        return None
    cands: list[dict] = []
    for it in group:
        a = _action(it)
        if a is None:
            continue
        if a.get("type") in ("TRIM_AND_TIGHTEN", "TIGHTEN_ONLY") and _usable_tighten(it) is None:
            return None                                   # a stop card with no carrier
        c = _candidate_from_item(it)
        if c is not None:
            cands.append(c)
    for e in extra or []:
        if not isinstance(e, dict) or e.get("reason_key") != "deterioration_floor":
            return None
        c = dict(e)
        c.setdefault("_sort", "")
        c.setdefault("target_weight", None)
        cands.append(c)
    if any(c.get("_report") == report_window.MAYBE for c in cands):
        return None                                       # #25: a MAYBE trim is conditional; never folds into / covers a sale
    shares = []
    for c in cands:
        n = act_sell_cover.valid_shares(c.get("trim_shares"))
        if n is None:
            return None                                   # invalid count: show every sell
        shares.append(n)
    for c, n in zip(cands, shares):
        c["trim_shares"] = n
    n_act = None
    if act_item.get("kind") in ("deterioration_trim", "sell_signal"):
        # SellSignalEitherOr: a Sell-signal trim is sized (`trim_shares`) like the deterioration one
        n_act = act_sell_cover.valid_shares(act_item.get("trim_shares"))
    payload = None
    if cands:
        winner = min(cands, key=_win_key)
        m = winner["trim_shares"]
        if n_act is None or n_act < m:
            losers = [c for c in cands if c is not winner]
            payload = {k: winner.get(k) for k in _PAYLOAD_KEYS}
            payload["directive_tail"] = _directive_tail(winner)
            payload["why_tail"] = _why_tail(winner, losers)
            # B-F: which rule won decides the card's "if you already sold" rider. A fixed-percent
            # winner (lock, deterioration floor) keeps the rider (its own, else the card's); a
            # holdings-netted winner (weak-large, concentration, earnings) already nets logged
            # sales, so a rider there would under-sell. Not part of `min_trim` (_PAYLOAD_KEYS).
            payload["fixed_pct"] = winner.get("reason_key") in _NAME_SIZED_REASONS
            payload["rider"] = (_text(winner.get("_rider"))
                                or _text(winner.get(fixed_trim_session.RIDER_KEY)))
    covers_book = any(c.get("reason_key") not in _NAME_SIZED_REASONS for c in cands)
    return (payload, covers_book)


def _text(v) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _is_earnings_card(item) -> bool:
    a = _action(item)
    return (item.get("_u6_kind") == "earnings"
            or (a is not None and a.get("reason_key") == "earnings"))


def _earnings_rider(item: dict) -> dict | None:
    """The rider a dropped earnings card leaves on the Act card, None when it has nothing
    to say (a rider of just a date label is not worth a line)."""
    trig = _text(item.get(_TRIG_NO_REENTRY))
    flag = _text(item.get("revision_flag_line"))
    if trig is None and flag is None:
        return None
    rider = {"label": _text(item.get("_fold_label")), "trigger": trig,
             "revision_flag_line": flag}
    return {k: v for k, v in rider.items() if v is not None}


def fold(items, act_today, extra_candidates=None) -> tuple[list, dict]:
    """(items_out, payloads). `payloads` = {T: min_trim dict} for each subject whose Act
    card must grow. See the module doc. Inputs are never mutated; the decision does not
    depend on the order of `items`."""
    out, payloads, _riders = fold_with_riders(items, act_today, extra_candidates)
    return out, payloads


def fold_with_riders(items, act_today, extra_candidates=None) -> tuple[list, dict, dict]:
    """`fold` plus the earnings riders: (items_out, payloads, riders), riders =
    {T: {label?, trigger?, revision_flag_line?}} for each settled subject whose tagged
    earnings card was dropped (see the module doc)."""
    return fold_full(items, act_today, extra_candidates)[:3]


def fold_full(items, act_today, extra_candidates=None) -> tuple[list, dict, dict, frozenset]:
    """`fold_with_riders` plus `covers` (A6 C1c): the frozenset of subjects whose Act card was
    settled and had at least one candidate that is a book rule (a `reason_key` other than
    "lock" / "deterioration_floor"), payload or not. A subject left as built is never in it."""
    src = list(items or [])
    extra_candidates = extra_candidates if isinstance(extra_candidates, dict) else {}
    extra_by_t = {_norm(k): v for k, v in extra_candidates.items() if _norm(k)}
    by_subject: dict[str, list[int]] = {t: [] for t in extra_by_t}
    for i, it in enumerate(src):
        if isinstance(it, dict):
            s = _norm(it.get(FOLD_KEY))
            if s:
                by_subject.setdefault(s, []).append(i)
    payloads: dict = {}
    riders: dict = {}
    covers: set = set()
    dropped: set = set()
    replaced: dict[int, dict] = {}
    for t in sorted(by_subject):
        idxs = by_subject[t]
        group = [src[i] for i in idxs]
        extra = extra_by_t.get(t)
        extra = extra if extra is not None else []
        res = _settle_subject(group, list(extra), act_item_for(act_today, t))
        if res is None:
            continue                                      # fail-safe: left as built
        payload = res[0]
        if payload is not None:
            payloads[t] = payload
        if res[1]:
            covers.add(t)
        for i in idxs:
            it = src[i]
            a = _action(it)
            typ = a.get("type") if a is not None else None
            if typ == "TRIM_AND_TIGHTEN":
                tg = _usable_tighten(it)
                new = dict(it)
                new["action"] = {"type": "TIGHTEN_ONLY", "new_stop": tg["new_stop"],
                                 "under_reduce": True}
                new["why"] = tg["why"]
                replaced[i] = new
            elif typ == "TIGHTEN_ONLY":
                tg = _usable_tighten(it)
                new = dict(it)
                new["action"] = {**a, "under_reduce": True}
                new["why"] = tg["why"]
                replaced[i] = new
            else:                                         # earnings / weak-large trim or Watch
                dropped.add(i)
                if _is_earnings_card(it) and t not in riders:
                    r = _earnings_rider(it)
                    if r is not None:
                        riders[t] = r
    out: list = []
    for i, it in enumerate(src):
        if i in dropped:
            continue
        if i in replaced:
            out.append(_strip_one(replaced[i]))
        elif isinstance(it, dict):
            out.append(_strip_one(it))
        else:
            out.append(it)
    return out, payloads, riders, frozenset(covers)


def apply_covers_book(act_item) -> bool:
    """Mark `act_item` (in place, like `apply_payload`) with `covers_book = True`: its sale
    also settles a book-rule trim, so `stale_withhold` reads it as book-level after a trade.
    Returns True for a dict; anything else returns False and changes nothing."""
    if not isinstance(act_item, dict):
        return False
    act_item["covers_book"] = True
    return True


def _rebased_tail(ft, d):
    """(clause text, report-trim value | None, drop_report_trim) for a card whose conditional
    leg (`fold_tail["cond"]`) must be re-said once the card sells `d` whole shares now (B-F,
    CondClauseNotRebased). A trim leg states ONE pre-report target: the card sold n (`cond["n"]`)
    and asked k more, so the target is n + k; once the card sells d the "more" is (n + k) - d, and
    the leg is dropped (text and report key) below one share. An exit leg is unchanged ("sell all
    of it"). A leg that can't be read, or no leg, returns ("", None, False): the card's report key
    is then left as it is."""
    from stock_analyzer import sell_signal_trim    # lazy: sell_signal_trim's import chain reaches portfolio
    cond = ft.get("cond") if isinstance(ft, dict) else None
    if not isinstance(cond, dict):
        return "", None, False
    kind, shares = cond.get("kind"), cond.get("shares")
    if kind == "trim":
        k = act_sell_cover.valid_shares(shares)
        # F6: `n` is read like every share count (a non-bool Integral or a whole finite float);
        # one that can't be read leaves the leg as the card built it (never a silent 0, which
        # would under-state the target by n)
        n = act_sell_cover.valid_need(cond.get("n"))
        if k is not None and d is not None and n is not None:
            more = n + k - d
            if more < 1:
                return "", None, True                  # the grown trim already meets the target
            k = more
        shares = k
    clause = sell_signal_trim.clause_text(
        kind, shares, deadline=cond.get("deadline"), ahead=cond.get("ahead"),
        by=cond.get("by"), more=True if d is not None else bool(cond.get("more")))
    return clause, (shares if kind == "trim" else None), False


def apply_payload(act_item, payload) -> bool:
    """Grow `act_item`'s `min_trim` (+ directive / why / reason) from one `fold` payload.

    A deterioration trim that grows states ONE size (R4 C7, BriefSkipSizeBlindTidy 2): its
    own "an approximate 25% reduction (n of m shares) is a reasonable floor" head would sit
    beside "At minimum, trim ..." and read as two sizes, so the directive starts from the
    size-free `FOLDED_DIRECTIVE_KEY` text the builder carried; `trim_shares` is untouched.

    B-F (CondClauseNotRebased, FixedFloorUnreadNoRider): a card that carries `fold_tail` (the
    Sell card's and the folded deterioration card's conditional "if it hasn't reported yet" leg,
    its unconfirmed-date clause, its unread rider) is re-said as base + size tail + the leg
    re-based to the grown size (`_rebased_tail`; `REPORT_TRIM_KEY` rewritten, or dropped with the
    leg) + the rider, LAST and once. The rider belongs to the WINNING rule: a fixed-percent
    winner (lock, deterioration floor) keeps one (its own, else the card's), a holdings-netted
    winner gets none (its size already nets logged sales) and `RIDER_KEY` is removed so
    `fixed_trim_session.keep_riders` doesn't put it back. A payload without `fixed_pct` keeps the
    card's rider as built. A card with no `fold_tail` and a Sell-signal kind (a legacy memoised
    Brief) keeps the old text path.
    Every text is built before the dict is touched, so a bad payload changes nothing.
    Returns True when applied."""
    if not isinstance(act_item, dict) or not isinstance(payload, dict):
        return False
    try:
        from stock_analyzer import sell_signal_trim    # lazy: see `_rebased_tail`
        mt = {k: payload.get(k) for k in _PAYLOAD_KEYS}
        base = act_item.get("directive") or ""
        tail_part = ""
        trigger_write = None                     # the plain trigger when the leg is dropped
        report_write = None                      # ("set", key, value) | ("drop", key)
        rider_write = None                       # ("set", text) | ("drop",)
        kind = act_item.get("kind")
        if kind in ("deterioration_trim", "sell_signal"):
            folded = _text(act_item.get(FOLDED_DIRECTIVE_KEY))
            if folded is not None:
                base = folded
                ft = act_item.get(sell_signal_trim.FOLD_TAIL_KEY)
                ft = ft if isinstance(ft, dict) else None
                if ft is not None or kind == "deterioration_trim":
                    d = act_sell_cover.valid_shares(payload.get("trim_shares"))
                    clause, rep, dropped = _rebased_tail(ft, d)
                    tail_part = clause
                    cond = ft.get("cond") if ft is not None else None
                    if isinstance(cond, dict) and cond.get("kind") == "trim":
                        rk = sell_signal_trim.REPORT_TRIM_KEY
                        if dropped:
                            report_write = ("drop", rk)
                            sw = ft.get("trigger_swap")
                            trig = act_item.get("trigger")
                            if (isinstance(sw, dict) and isinstance(trig, str)
                                    and sw.get("maybe") and sw.get("plain")
                                    and sw["maybe"] in trig):
                                # F4: no pre-report leg left, so "if it has already reported"
                                # would imply a difference that no longer exists
                                trigger_write = trig.replace(sw["maybe"], sw["plain"], 1)
                        elif rep is not None:
                            cur = act_item.get(rk)
                            cur = dict(cur) if isinstance(cur, dict) else {}
                            cur.setdefault("deadline", cond.get("deadline"))
                            cur["shares"] = rep
                            report_write = ("set", rk, cur)
                    su = _text(ft.get("su_clause")) if ft is not None else None
                    if su is not None:
                        tail_part += " " + su
                    own = (_text(act_item.get(fixed_trim_session.RIDER_KEY))
                           or (_text(ft.get("rider")) if ft is not None else None))
                    rider = own
                    if "fixed_pct" in payload:
                        if payload.get("fixed_pct"):
                            rider = _text(payload.get("rider")) or own
                        else:
                            rider = None
                            rider_write = ("drop",)
                    if rider is not None:
                        tail_part += " " + rider
                        if rider != _text(act_item.get(fixed_trim_session.RIDER_KEY)):
                            rider_write = ("set", rider)
                    elif (rider_write is not None and own is not None
                          and isinstance(cond, dict) and cond.get("kind") == "trim"
                          and report_write is not None and report_write[0] == "set"):
                        # F1: a holdings-netted winner and a trim leg that survives on an unread
                        # journal: the leg's M is not netted, so say how to net it (LAST, once)
                        m_own = _OWN_RIDER.match(own)
                        if m_own is not None:
                            m = report_write[2]["shares"]
                            tail_part += " " + _LEG_RIDER.format(
                                t=m_own.group(1), when=m_own.group(2), m=m, sw=share_word(m))
        directive = base + str(payload.get("directive_tail") or "") + tail_part
        why = (act_item.get("why") or "") + str(payload.get("why_tail") or "")
        reason = f"{directive} {why}".strip()
    except Exception:  # noqa: BLE001 — never half-apply
        return False
    act_item["min_trim"] = mt
    act_item["directive"] = directive
    act_item["why"] = why
    # `reason` was synthesized in _consolidate_act_today before this; refresh it so its
    # readers (premarket tooltip) see the minimum trim too; quick_research no longer reads it.
    act_item["reason"] = reason
    if trigger_write is not None:
        act_item["trigger"] = trigger_write
    if report_write is not None:
        if report_write[0] == "drop":
            act_item.pop(report_write[1], None)
        else:
            act_item[report_write[1]] = report_write[2]
    if rider_write is not None:
        if rider_write[0] == "drop":
            act_item.pop(fixed_trim_session.RIDER_KEY, None)
        else:
            act_item[fixed_trim_session.RIDER_KEY] = rider_write[1]
    return True


def apply_rider(act_item, rider) -> bool:
    """Write one `fold_with_riders` rider on `act_item` as `earnings_rider` (only the
    non-empty text parts, copied). Returns True when written; a bad input, or a rider with
    neither a Trigger nor a flag line, changes nothing."""
    if not isinstance(act_item, dict) or not isinstance(rider, dict):
        return False
    clean = {k: _text(rider.get(k)) for k in _RIDER_PARTS}
    clean = {k: v for k, v in clean.items() if v is not None}
    if "trigger" not in clean and "revision_flag_line" not in clean:
        return False
    act_item[RIDER_KEY] = clean
    return True


def rider_lines(act_item) -> tuple[str | None, str | None]:
    """The two plain-text lines app.py shows under an Act card for its `earnings_rider`:
    ("Earnings in 3d: <Trigger>" | None, rating-change flag line | None). No emoji and no
    markup (the renderer adds them and escapes); a missing part is None, never "None"."""
    rider = act_item.get(RIDER_KEY) if isinstance(act_item, dict) else None
    if not isinstance(rider, dict):
        return (None, None)
    label, trig, flag = (_text(rider.get(k)) for k in _RIDER_PARTS)
    earn = None
    if trig is not None:
        earn = f"Earnings {label}: {trig}" if label is not None else f"Earnings: {trig}"
    return (earn, flag)


def shows_journal_context(item) -> bool:
    """True when the 📒 journal-context block belongs under an Act card: its `min_trim`
    came from the weak-large rule. A `min_trim` with no `reason_key` (a legacy memoized
    Brief) reads as weak-large, as it always did; any other reason shows no block."""
    if not isinstance(item, dict):
        return False
    mt = item.get("min_trim")
    if not mt or not isinstance(mt, dict):
        return False
    rk = mt.get("reason_key")
    return rk is None or rk == "weak_large"

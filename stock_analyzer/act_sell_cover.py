"""Gate module: how many shares today's Act Today call commits to selling per name
(DeferSizeBlind C1, docs/plans/defer-size-blind.md).

The standing trim surfaces (🔧 Tune-up, 🔗 Risk Analysis, the ⚖️ Rebalancer) used to
defer a ceiling / drift trim whenever the ticker was in a SET of Act Today sell
tickers, however small that sell was: a 1-share macro trim on a 30% holding hid the
ceiling trim to `SINGLE_NAME_CEILING` (about half the position). This module reads
each Act sell as the FEWEST shares it commits to selling (a lower bound), so a surface
defers only to a sell that is at least as large as its own trim. Pure (no streamlit,
no I/O; inputs are never mutated).

  item_covers(item)              -> {TICKER: {"exit": bool, "shares": int | None}}
  sell_cover_summary(act, review) -> {TICKER: {"exit": bool, "shares": int | None}}
  view_sell_cover(view)          -> that map | None   (None = Act Today view offline)
  cover_for(cover, ticker)       -> one ticker's entry | None  (None = not sold)
  cover_state(entry, need)       -> "show" | "covered" | "partial" | "unknown"
  cover_note(state, ticker, noun, tail, entry) -> str | None
  beside_note(state, ticker, noun) -> str | None  (a Brief card kept beside an Act sell)
  conditional_trim_tickers(view) -> frozenset | None  (names with a "maybe" report-day trim)
  conditional_beside_note(ticker, noun) -> str    (the line a definite card shows beside one)

THE SHAPE: absent from the map = the name is not sold. `exit` True = the whole
position goes (stop breach, deterioration exit). `shares` = the largest whole-share
count any one sell on the name commits to (U6: "at least N" sells do not add), None =
sold but no structured count (unknown). Per ticker: any exit wins; else the largest
valid count; else unknown.

Never a sell (same membership as `held_trim_owner.brief_sell_names_ticker`): a conditional
("watch the close") stop breach (B1, `conditional_exit.is_conditional`: below the stop only on
today's live price), a report-day MAYBE earnings trim (#25, `report_window.is_conditional_trim`: it
applies only if the company hasn't reported yet), Act kind `risk` (its ticker is an attribution), `critical_news`, `premortem_triggered`, a macro
Act item, a WATCH / HOLD / TIGHTEN_ONLY review item. `risk_off_derisk` is a sell of
unknown size (owner Q2 2026-11-26 / 11-27, kept in batch 1d: never a full cover, because the
other card is re-sized from the new book after the risk-off sale). A
`sell_signal` covers only up to its `min_trim` shares (owner Q1), else unknown. A
`deterioration_trim` covers the larger of its own `trim_shares` and its `min_trim`
shares (a bigger same-name Review trim folded onto it, `act_trim_fold`).

THE FAIL DIRECTIONS (the card is never hidden on a guess): cover None never defers;
an unknown size never fully defers; a malformed entry reads unknown. The card's own
size is NOT reduced by the Act sale: that would mix a Brief-time count with a
render-time book (one freshness per number).

No `$`, `**` or share count in any produced text (🙈 Hide values masks shares).
"""
from __future__ import annotations

import math
import numbers

from stock_analyzer import conditional_exit, report_window
from stock_analyzer.decision_bucket import EXIT_KINDS, _ACT_REVIEW_TYPES

# Act kinds that sell the whole position. SellSignalEitherOr: `sell_signal` is a sized TRIM
# (read separately below); only `sell_signal_exit` (a Strong Sell before earnings) is a full exit.
_FULL_EXIT_KINDS = frozenset(EXIT_KINDS)

STATE_SHOW = "show"
STATE_COVERED = "covered"
STATE_PARTIAL = "partial"
STATE_UNKNOWN = "unknown"


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _count(v, minimum: int) -> int | None:
    """A whole-share count >= `minimum`, or None. A non-bool int, or a finite integral
    float (cast to int); anything else (bool, "2", NaN, inf, 1.5, None) is None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, numbers.Integral):
        n = int(v)
    elif isinstance(v, numbers.Real):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(f) or f != math.floor(f):
            return None
        n = int(f)
    else:
        return None
    return n if n >= minimum else None


def valid_shares(v) -> int | None:
    """A valid Act sell count: a whole number of shares >= 1, else None (unknown)."""
    return _count(v, 1)


def valid_need(v) -> int | None:
    """A valid card / row size: a whole number of shares >= 0 (0 = the card sizes no
    trade), else None (unknown)."""
    return _count(v, 0)


def item_covers(item) -> dict:
    """The cover(s) one Act / Review item gives: {TICKER: {"exit", "shares"}}.

    Empty dict = the item is not a sell. Membership equals
    `held_trim_owner.brief_sell_names_ticker` (see module doc).

    B1 (`conditional_exit`): a stop breach below the stop only on today's live price, with the
    last close above it ("watch the close"), sells nothing today, so it is not a sale here. Any
    other stop breach (a definite timing, or an unknown / missing / malformed one) is a full exit."""
    if not isinstance(item, dict):
        return {}
    if conditional_exit.is_conditional(item):
        return {}
    if report_window.is_conditional_trim(item):
        return {}
    kind = item.get("kind")
    if kind:
        t = _norm(item.get("ticker"))
        if not t:
            return {}
        if kind in _FULL_EXIT_KINDS:
            return {t: {"exit": True, "shares": None}}
        if kind == "sell_signal":
            # SellSignalEitherOr: a sized trim, like `deterioration_trim`: the larger of its own
            # `trim_shares` and a larger same-name Review trim folded onto it (`min_trim`), else
            # unknown (the max, never the sum: owner Q6)
            mt = item.get("min_trim")
            own = valid_shares(item.get("trim_shares"))
            folded = valid_shares(mt.get("trim_shares")) if isinstance(mt, dict) else None
            counts = [n for n in (own, folded) if n is not None]
            return {t: {"exit": False, "shares": max(counts) if counts else None}}
        if kind == "deterioration_trim":
            # The card's own floor, or the larger same-name Review trim folded onto it
            # (BriefSkipSizeBlind): the max of the two valid counts.
            mt = item.get("min_trim")
            own = valid_shares(item.get("trim_shares"))
            folded = valid_shares(mt.get("trim_shares")) if isinstance(mt, dict) else None
            counts = [n for n in (own, folded) if n is not None]
            return {t: {"exit": False, "shares": max(counts) if counts else None}}
        if kind == "risk_off_derisk":
            # owner Q2: never a full cover (the other card is re-sized from the new book after the
            # risk-off sale). `risk_off` is a label for `cover_note` only.
            return {t: {"exit": False, "shares": None, "risk_off": True}}
        return {}
    action = item.get("action")
    if not (isinstance(action, dict) and action.get("type") in _ACT_REVIEW_TYPES):
        return {}
    n = valid_shares(action.get("trim_shares"))
    t_item = _norm(item.get("ticker"))
    t_trim = _norm(action.get("trim_ticker"))
    out: dict = {}
    # A macro trim carries its subject in `trim_ticker`; the shares belong to it.
    subject = t_trim or t_item
    if subject:
        out[subject] = {"exit": False, "shares": n}
    if t_item and t_item != subject:
        out[t_item] = {"exit": False, "shares": None}
    return out


def _merge(into: dict, t: str, cov: dict) -> None:
    cur = into.get(t)
    if cur is None:
        into[t] = {"exit": bool(cov.get("exit")), "shares": cov.get("shares")}
        if cov.get("risk_off") is True:
            into[t]["risk_off"] = True
        return
    if cur["exit"] or cov.get("exit"):
        into[t] = {"exit": True, "shares": None}
        return
    a, b = cur["shares"], cov.get("shares")
    if a is None:
        best = b
    elif b is None:
        best = a
    else:
        best = max(a, b)                                     # U6: "at least N" sells do not add
    into[t] = {"exit": False, "shares": best}
    # the label holds only while every countless sell on the name is a risk-off de-risk
    if best is None and cur.get("risk_off") is True and cov.get("risk_off") is True:
        into[t]["risk_off"] = True


def sell_cover_summary(act_today, review) -> dict:
    """Combine every Act / Review item into one {TICKER: {"exit", "shares"}} map."""
    out: dict = {}
    for it in list(act_today or []) + list(review or []):
        for t, cov in item_covers(it).items():
            _merge(out, t, cov)
    return out


def view_sell_cover(view) -> dict | None:
    """The cover map for the Act Today VIEW Home renders (`act_today_view(...)`), or None
    when that view could not be built (not a dict, or `state == "offline"`).

    Reads `view["active"]`, the post-demotion Act bucket, so a stop breach whose live
    price recovered (moved to `resolved`) never covers anything."""
    if not isinstance(view, dict) or view.get("state") == "offline":
        return None
    active = view.get("active")
    return sell_cover_summary(active if isinstance(active, list) else [], [])


def cover_for(cover, ticker):
    """One ticker's entry from a cover map (case-insensitive), or None = not sold.

    A non-dict map (None / a stale caller's set) is None: nothing is deferred. An entry
    that is present but not a dict reads as sold with an unknown size."""
    if not isinstance(cover, dict):
        return None
    want = _norm(ticker)
    if not want:
        return None
    if want in cover:
        entry = cover[want]
    else:
        entry = None
        found = False
        for k, v in cover.items():
            if _norm(k) == want:
                entry, found = v, True
                break
        if not found:
            return None
    return entry if isinstance(entry, dict) else {"exit": False, "shares": None}


def cover_state(entry, need) -> str:
    """show | covered | partial | unknown for one card / row against one cover entry.

    entry None (not sold)              -> show (the caller's own rules apply)
    exit                               -> covered
    need == 0 (the card sizes no trade) -> covered (owner Q8)
    shares >= need (both known)        -> covered (equality covers: floored whole shares)
    shares < need                      -> partial (keep the card at its full size + a line)
    shares or need unknown             -> unknown (keep the card + a line)

    Invariant: covered => exit, or need == 0, or shares >= need."""
    if entry is None:
        return STATE_SHOW
    if not isinstance(entry, dict):
        entry = {"exit": False, "shares": None}
    if entry.get("exit") is True:
        return STATE_COVERED
    n = valid_need(need)
    if n == 0:
        return STATE_COVERED
    s = valid_shares(entry.get("shares"))
    if s is None or n is None:
        return STATE_UNKNOWN
    return STATE_COVERED if s >= n else STATE_PARTIAL


_NEW_BOOK = ("once it is logged this {noun} is re-sized from your new book, "
             "so it is not a second sale on top of it.")


def cover_note(state, ticker, noun, tail=None, entry=None) -> str | None:
    """The line a kept card / row shows beside an Act Today sell that does not fully
    cover it. `noun` = "ceiling trim" (Tune-up / Risk Analysis), "row" (Rebalancer) or
    "beta trim" (Tune-up beta card). `tail` replaces the default "re-sized from your
    new book" ending (the beta card is a trim to the beta target (capped), not a trim to
    a ceiling, so it passes its own). `entry` = the name's cover entry
    (`cover_for(cover, ticker)`): an UNKNOWN state whose entry is a risk-off de-risk
    (`risk_off` True) says why it isn't counted instead of "couldn't be compared"
    (W1 C2, RiskOffCoverUnknownWording; owner Q2: a risk-off trim never covers another trim,
    because the other card is re-sized from the new book after the risk-off sale). None for any other state.
    No `$`, `**` or share count: the note is rendered unmasked, so it never carries the
    Act sale's count (🙈 Hide values masks shares)."""
    t = _norm(ticker) or "that name"
    tail = _NEW_BOOK.format(noun=noun) if tail is None else str(tail)
    if state == STATE_PARTIAL:
        return (f"🏠 Today's Act Today call also sells {t}, but fewer shares than this "
                f"{noun}. Do that sale first (🏠 Home); {tail}")
    if state == STATE_UNKNOWN:
        if isinstance(entry, dict) and entry.get("risk_off") is True:
            return (f"🏠 Today's Act Today de-risk trim on {t} "
                    f"isn't counted against this {noun}. Do that first; {tail}")
        return (f"🏠 Today's Act Today call also sells {t} (🏠 Home), and its size couldn't "
                f"be compared with this {noun}. Do that sale first; {tail}")
    return None


def conditional_trim_tickers(view) -> frozenset | None:
    """The tickers today's Act Today VIEW carries a conditional ("maybe") report-day trim
    on (`report_window.is_conditional_trim`: it applies only if the company hasn't reported
    yet), upper-cased; None when the view couldn't be built (same rule as `view_sell_cover`).

    W1 C2 (TuneupBesideConditionalNote). Such an item is never a sale in `item_covers`, so it
    never covers a card; this only lets a definite card NAME it (`conditional_beside_note`)."""
    if not isinstance(view, dict) or view.get("state") == "offline":
        return None
    active = view.get("active")
    out: set = set()
    for it in (active if isinstance(active, list) else []):
        if not report_window.is_conditional_trim(it):
            continue
        a = it.get("action")
        for raw in (it.get("ticker"), a.get("trim_ticker") if isinstance(a, dict) else None):
            if _norm(raw):
                out.add(_norm(raw))
    return frozenset(out)


def conditional_beside_note(ticker, noun) -> str:
    """The line a DEFINITE trim card / row shows when today's Act Today call also carries a
    conditional report-day trim of the same name. Both point to selling; the conditional one is
    never counted against this card. `noun` as in `cover_note`. No `$`, `**` or share count."""
    t = _norm(ticker) or "that name"
    return (f"🏠 Today's Act Today call also has a conditional trim on {t} (it applies only if "
            f"the company hasn't reported yet). Both point to selling, and that one isn't "
            f"counted against this {noun}.")


def beside_note(state, ticker, noun) -> str | None:
    """The sentence a Brief sell card carries when the same name ALSO has a sell in
    today's Act Today call that does not cover it (brief-consolidation C2 / C3, docs/plans/
    brief-consolidation-spec.md). `noun` = "trim" (risk-off) or "pre-event trim" (macro).

    covered -> the Act sale already counts as this card (so it is not a second sale);
    partial -> sell this card's size in total, not the two added together;
    unknown -> the Act sale's size couldn't be compared: treat this card as the minimum.
    `show` (the name has no Act sell) and any other state -> None. Unlike `cover_note`,
    which words a standing surface, this words a Brief card, so it carries no "🏠".
    No `$`, `**` or share count."""
    t = _norm(ticker) or "that name"
    if state == STATE_COVERED:
        return (f"{t} also has a sell at least this large in today's Act Today call; "
                f"that sale counts as this {noun}, so don't add this one on top of it.")
    if state == STATE_PARTIAL:
        return (f"{t} also has a smaller sell in today's Act Today call; sell this "
                f"{noun}'s size in total, not the two added together.")
    if state == STATE_UNKNOWN:
        return (f"{t} also has its own sell in today's Act Today call, and its size "
                f"couldn't be compared with this {noun}; treat this {noun} as the minimum, "
                "not an extra sale on top.")
    return None

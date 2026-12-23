"""
Decision bucketing — split the Brief's defensive items into "Act Today"
(a genuine trade decision the user should make today) vs "Monitoring /
Awareness" (FYI; nothing to execute). This is the calm-advisor layer: it keeps
the urgent list to real decisions so the app reads like an advisor, not a
churning watchlist (§2B persona).

Pure logic — no Streamlit / no I/O. The renderer keys off the added `_source`
field ("act"|"review") to pick the right card template, while the bucket
("act"|"aware") decides which section the item appears in. The two are
independent: e.g. a review-origin TRIM_TO_TARGET renders as a review card but
sits in the Act bucket; an act-origin macro item renders as an act card but
sits in Awareness.
"""

from stock_analyzer import conditional_exit
from stock_analyzer.constants import (
    BUCKET_TIGHTEN_ONLY_IS_ACT,
    BUCKET_CRITICAL_NEWS_IS_ACT,
)

# act_today `kind`s that are genuine same-day trade decisions.
# deterioration_exit / deterioration_trim are included: their card language is
# "→ ACT: Reduce aggressively" which belongs in Act Today, not Monitoring.
# premortem_triggered (docs/plans/premortem-enforcement.md, added 2026-08-03)
# is a genuine same-day decision too — the investor's OWN stated exit
# condition has fired and they haven't acted — but it is NOT in
# _REDUCE_ACT_KINDS below: its directive is "reconsider or recommit," not a
# reduce, so it deliberately does not suppress a same-ticker "hold" card the
# way an actual reduce card does (user-confirmed Q4: shows alongside other
# cards on the same ticker, never merges/suppresses).
_ACT_KINDS = frozenset({
    "stop_breach", "sell_signal", "sell_signal_exit", "risk", "risk_off_derisk",
    "deterioration_exit", "deterioration_trim", "premortem_triggered",
})
# review `action.type`s that are genuine trades (free/raise capital, reduce risk).
_ACT_REVIEW_TYPES = frozenset({"TRIM_AND_TIGHTEN", "TRIM_TO_TARGET", "PROTECTIVE_TRIM"})

# Act-lane items whose directive is to REDUCE a position (trim / exit / sell /
# stop-out). When one of these is live for a ticker, a same-ticker "hold /
# monitor" critical-news card is contradictory clutter ("hold for now" next to
# "trim 23%→8%" — the SPCX split-brain): the actionable reduce wins and the
# headline folds into it. Reduce cards from BOTH streams count (act-origin
# stop/sell/risk/deterioration + review-origin trim variants).
_REDUCE_ACT_KINDS = frozenset(
    {"stop_breach", "sell_signal", "sell_signal_exit", "risk", "deterioration_exit",
     "deterioration_trim", "risk_off_derisk"}
)

# ── Severity split WITHIN the reduce set — the single source of truth ──────────
# EXIT = "close the position"; TRIM = "cut it back". Consumers that need a badge
# or a bucket label (summary_view.position_status_badge, bucket_act_by_type)
# import these rather than re-declaring a parallel copy: TRIM is DERIVED as the
# remainder, so a kind added to _REDUCE_ACT_KINDS lands in TRIM automatically
# instead of silently falling through to WATCH in each copy.
# SellSignalEitherOr: the Sell signal is a sized TRIM ("sell_signal", in TRIM_KINDS); only a Strong
# Sell inside the earnings window is an exit ("sell_signal_exit").
EXIT_KINDS = frozenset({"stop_breach", "deterioration_exit", "sell_signal_exit"})
TRIM_KINDS = _REDUCE_ACT_KINDS - EXIT_KINDS


def _ticker(item: dict) -> str:
    # Fall back to action.trim_ticker: a macro PROTECTIVE_TRIM card carries
    # ticker=None with its real subject in action.trim_ticker (matches the
    # producer-side macro dedup convention), so the reconciler can still match
    # it against a same-ticker news card. NB: act-origin cards (critical_news,
    # macro) carry a STRING `action`, not a dict — guard with isinstance so the
    # fallback never does .get() on a string.
    t = item.get("ticker")
    if t:
        return str(t).upper()
    act = item.get("action")
    if isinstance(act, dict):
        return str(act.get("trim_ticker") or "").upper()
    return ""


def _is_reduce(item: dict) -> bool:
    """True when the item's directive is to reduce the position."""
    if item.get("_source") == "act":
        return str(item.get("kind", "")) in _REDUCE_ACT_KINDS
    if item.get("_source") == "review":
        return str((item.get("action") or {}).get("type", "")) in _ACT_REVIEW_TYPES
    return False


# Fields that render a critical-news card's "hold for now" read; a converted risk
# card must not carry them (the Act card renderer prints directive / why / trigger
# whenever they are present, so a leftover would put the hold line back). `det_watch`
# (B2 C1, CriticalNewsHidesDetWatch) is the hidden deterioration Watch's state the card
# carries for the exit_signals capture: it goes with the `trigger` line that words it, so
# that line never lands on a risk / TRIM card.
_NEWS_ONLY_KEYS = frozenset({"directive", "why", "trigger", "news_headline",
                             "news_compound", "reason", "det_watch"})


def critical_news_as_risk(item) -> dict | None:
    """A risk card carrying a critical_news card's merged risk flags, or None.

    `daily_briefing._consolidate_act_today` can make a same-ticker `critical_news`
    card the PRIMARY of a merged group and gather the `risk` cards' flags (e.g. a
    sector-concentration flag with its rebalance-plan payload) onto it. Dropping that
    card because the ticker also has a reduce call (`_reconcile_act`, the risk-off
    fold) would drop the breach flag with it. This returns the card re-cast as a risk
    card (`kind="risk"`, the `RISK — …` action text and `reason` the consolidation
    builds, the news-only hold fields removed) so the caller keeps it instead.
    None when the item is not a critical_news card or carries no non-empty
    `risk_flags` (then the caller drops it exactly as before). Never mutates `item`.
    """
    if not isinstance(item, dict) or str(item.get("kind", "")) != "critical_news":
        return None
    flags = item.get("risk_flags")
    if not isinstance(flags, list) or not flags:
        return None
    out = {k: v for k, v in item.items() if k not in _NEWS_ONLY_KEYS}
    ticker = str(item.get("ticker") or "").upper()
    flags = list(flags)
    out["kind"] = "risk"
    out["icon"] = "⚠️"
    out["risk_flags"] = flags
    out["action"] = (f"RISK — {len(flags)} flags on {ticker}" if len(flags) > 1
                     else f"RISK — {(flags[0] or {}).get('title', 'Risk Alert')}")
    out["reason"] = " ".join(
        str((f or {}).get("recommendation", "")) for f in flags).strip()
    return out


# R4 C3: the key a news fold leaves on the card that received the "also flagged on recent
# negative headlines" note (the exact text appended to its `why`). Read by
# `act_name_collapse`, so a risk-off card folded into a same-name sale does not drop it.
NEWS_FOLD_NOTE_KEY = "news_fold_note"


def _reconcile_act(items: list[dict]) -> list[dict]:
    """Collapse the contradictory hold-vs-reduce split-brain in the Act bucket.

    The Act lane is fed by two un-cross-deduped streams (act_today +
    review_list); a ticker can therefore land BOTH an actionable reduce (trim /
    exit / sell / stop) AND a softer "MONITOR — Critical News: hold for now"
    card. They contradict. Rule: if a ticker has any reduce card, drop that
    ticker's critical-news card and fold a one-line flag into the reduce card's
    `why` (the headline detail stays one Analyze-click away). Tickers with a
    news card but NO reduce card are untouched (a winner with a single headline
    keeps its monitor card). Genuinely distinct, compatible cards are preserved —
    only the hold↔reduce contradiction is collapsed.

    A `kind == "risk"` card is NOT a reduce call for this fold (brief-consolidation
    C1, 2026-11-27): the sector Hard Cap card's ticker is an attribution (the
    sector's largest holding), so it sells nothing on that name and a same-name
    "Hold for now" news card is not contradicted by it. It neither makes its ticker
    a reduce ticker nor receives the "also flagged on headlines" note.
    """
    def _sells(it: dict) -> bool:
        return _is_reduce(it) and str(it.get("kind", "")) != "risk"

    reduce_tickers = {_ticker(it) for it in items if _sells(it) and _ticker(it)}
    out: list[dict] = []
    folded: set = set()
    converted: list[dict] = []     # news cards kept as risk cards (their flags matter)
    for it in items:
        t = _ticker(it)
        if str(it.get("kind", "")) == "critical_news" and t in reduce_tickers:
            folded.add(t)          # drop the contradictory "hold" card
            _risk = critical_news_as_risk(it)
            if _risk is not None:  # ... but never the risk flags merged onto it
                out.append(_risk)
                converted.append(_risk)
            continue
        out.append(it)
    # Annotate the (first) reduce card per folded ticker so the news isn't lost.
    if folded:
        _note = ("⚠ Also flagged on recent negative headlines — already factored "
                 "into this reduce; it isn't a separate 'hold'.")
        for it in out:
            t = _ticker(it)
            if (t in folded and _sells(it)
                    and not any(it is c for c in converted)):
                it["why"] = f"{it.get('why', '').strip()}  {_note}".strip()
                # R4 C3: the same text as a structured key, so the Act Today view can carry
                # it onto a same-name sale when a risk-off card folds into it. Appended, as
                # daily_briefing._fold_news does, so an earlier fold's headline is kept.
                _prev = str(it.get(NEWS_FOLD_NOTE_KEY) or "").strip()
                it[NEWS_FOLD_NOTE_KEY] = f"{_prev}  {_note}".strip()
                folded.discard(t)
    return out


def classify_bucket(item: dict) -> str:
    """Return "act" or "aware" for one defensive item.

    Reads `_source` ("act" = from act_today, "review" = from review_list) plus
    `kind` / `action.type`. Borderlines (critical_news, TIGHTEN_ONLY) are
    governed by the constants flags. Anything unrecognised → "aware" (fail to
    the calm bucket; never invent an Act).
    """
    src = item.get("_source")
    if src == "act":
        kind = str(item.get("kind", ""))
        if kind in _ACT_KINDS:
            return "act"
        if kind == "critical_news":
            return "act" if BUCKET_CRITICAL_NEWS_IS_ACT else "aware"
        return "aware"  # macro and anything else
    if src == "review":
        atype = str((item.get("action") or {}).get("type", ""))
        if atype in _ACT_REVIEW_TYPES:
            return "act"
        if atype == "TIGHTEN_ONLY":
            return "act" if BUCKET_TIGHTEN_ONLY_IS_ACT else "aware"
        return "aware"  # WATCH and anything else
    return "aware"


def split_defensive(act_today: list | None, review_list: list | None) -> dict:
    """Split act_today + review_list into {"act": [...], "aware": [...]}.

    Each returned item is a shallow copy of the original with `_source` added
    (so every original field — directive/why/trigger/risk_flags/action/headline
    and the data the Analyze / Mark-Done buttons need — is preserved). Order is
    act_today items first, then review items, within each bucket (matching the
    pre-split top-to-bottom reading order).
    """
    act_items: list[dict] = []
    aware_items: list[dict] = []
    for it in (act_today or []):
        x = {**it, "_source": "act"}
        (act_items if classify_bucket(x) == "act" else aware_items).append(x)
    for it in (review_list or []):
        x = {**it, "_source": "review"}
        (act_items if classify_bucket(x) == "act" else aware_items).append(x)
    # Cross-stream reconciliation: a ticker being reduced shouldn't also show a
    # contradictory "hold/monitor" news card in the same lane (the SPCX case).
    act_items = _reconcile_act(act_items)
    return {"act": act_items, "aware": aware_items}


def reduce_call_items(act_today: list | None, review_list: list | None) -> dict[str, dict]:
    """Map ticker → its reduce-call item (directive / why / tier preserved),
    across BOTH Brief lanes.

    Same canon as `reduce_call_tickers` (which returns just the keys), for a
    consumer that needs the REASON — e.g. the Analysis page's "under a Reduce/
    Exit call" reconciliation banner reads the item's `action`/`why`. First
    reduce item per ticker wins in split order: the `act` bucket, then `aware`.
    NB: `deterioration_exit`/`_trim` and review-origin trims all classify to the
    ACT bucket. A name carrying BOTH will have the deterioration item first (act_today
    is iterated before review_list); first-per-ticker wins. The gate is unaffected
    (suppression fires regardless); only the banner's displayed reason differs.
    Exception (B1): a conditional "watch the close" stop is replaced by a later NON-conditional
    reduce item on the same ticker, so the Summary badge, the sell-trigger prefill and the
    Analysis banner name the sale that is actually on the card list. The key set is unchanged.
    Pure; safe on None/empty.
    """
    _split = split_defensive(act_today, review_list)
    out: dict[str, dict] = {}
    for it in (_split["act"] + _split["aware"]):
        if _is_reduce(it):
            t = _ticker(it)
            if not t:
                continue
            # B1: a "watch the close" stop sells nothing today, so a real sale on the same name
            # (a risk-off or Review trim, a Sell) replaces it as the name's reduce call; every
            # other pair keeps the first item. An Act `risk` card never replaces it: its ticker
            # is an attribution (e.g. the sector's largest holding), not a sale of that name
            # (memory card_ticker_semantics; register ReduceCallFirstItemHides).
            if t not in out or (conditional_exit.is_conditional(out[t])
                                and not conditional_exit.is_conditional(it)
                                and str(it.get("kind") or "") != "risk"):
                out[t] = it
    return out


def reduce_call_tickers(act_today: list | None, review_list: list | None) -> set[str]:
    """Tickers under an active Reduce/Exit call, across BOTH Brief lanes.

    For consumers OUTSIDE the Brief (e.g. the Overview's Opportunity Signals)
    that must not surface an "add on a pullback" for a name the Brief is telling
    you to reduce. Uses the SAME `_is_reduce` / `_ticker` canon as the Act-bucket
    reconciler — act-origin reduce `kind`s (stop / sell / risk / deterioration /
    risk-off) AND review-origin trim `action.type`s — so the two surfaces can
    never drift out of agreement, and it survives split_defensive re-bucketing
    (scans both act + aware). Pure; safe on None/empty.
    """
    return set(reduce_call_items(act_today, review_list).keys())


def bucket_act_by_type(act_items: list[dict] | None) -> dict:
    """Group Act Today items into EXIT / TRIM / WATCH buckets.

    Reuses the existing kind / action.type canon so chips match the cards.
    Operates on the ALREADY-SPLIT act bucket (output of split_defensive's
    "act" key), not on the raw act_today / review_list lists.

    Buckets read the module-level canon (EXIT_KINDS / TRIM_KINDS derived from
    _REDUCE_ACT_KINDS, and _ACT_REVIEW_TYPES) — no parallel copy lives here, so
    a kind added to the canon cannot silently become WATCH.

    EXIT kinds : EXIT_KINDS  (stop_breach, deterioration_exit, sell_signal_exit)
    TRIM kinds : TRIM_KINDS  (the rest of _REDUCE_ACT_KINDS) + _ACT_REVIEW_TYPES
    WATCH      : premortem_triggered, critical_news, and anything else that
                 landed in the act bucket but is not a reduce directive

    Returns
    -------
    dict with keys:
      EXIT   : list of items
      TRIM   : list of items
      WATCH  : list of items
      counts : {"EXIT": N, "TRIM": N, "WATCH": N}
    """
    exit_items: list[dict] = []
    trim_items: list[dict] = []
    watch_items: list[dict] = []

    for item in (act_items or []):
        src = item.get("_source")
        if src == "act":
            # B1: a "watch the close" stop sells nothing today, so `sale_kind` (STOP_WATCH, in
            # no sale set) puts it in WATCH; every other timing keeps the item's own kind.
            kind = str(conditional_exit.sale_kind(item) or "")
            if kind in EXIT_KINDS:
                exit_items.append(item)
            elif kind in TRIM_KINDS:
                trim_items.append(item)
            else:
                watch_items.append(item)
        elif src == "review":
            # isinstance guard rather than `(x or {}).get(...)`: act-origin cards
            # carry a STRING `action` (see _ticker's note), and `"str" or {}`
            # evaluates to the string, so .get() on it would raise. Unreachable
            # today because this branch is review-only, but the string-action
            # shape is real and one line away.
            _act = item.get("action")
            atype = str(_act.get("type", "")) if isinstance(_act, dict) else ""
            if atype in _ACT_REVIEW_TYPES:
                trim_items.append(item)
            else:
                watch_items.append(item)
        else:
            watch_items.append(item)

    return {
        "EXIT":   exit_items,
        "TRIM":   trim_items,
        "WATCH":  watch_items,
        "counts": {
            "EXIT":  len(exit_items),
            "TRIM":  len(trim_items),
            "WATCH": len(watch_items),
        },
    }


def is_news_only_card(item: dict) -> bool:
    """True for a card that exists only because of negative headlines: the Act
    critical-news card or a Review news WATCH (docs/plans/held-news-coverage.md)."""
    return str(item.get("kind", "")) == "critical_news" or item.get("watch_kind") == "news"


def all_flagged_tickers(
    act_today: list | None,
    review_list: list | None,
    *,
    ignore_news: bool = False,
) -> set[str]:
    """Every ticker carrying ANY card in either Brief lane — not just reduce cards.

    Broader than `reduce_call_tickers` by design (2026-07-29 audit finding H6,
    originally for the risk-off de-risk exclusion set): a WATCH-type review card
    ("not an action yet") must still block a same-render contradictory "add to
    this position" pick, not just a TRIM/EXIT. Uses `_ticker()` so ticker=None /
    action.trim_ticker items (macro cards) resolve correctly. Pure; safe on
    None/empty.

    NOTE (2026-10-18, chunk 7a): the held-name ADD lane no longer uses this set
    -- it reads `add_blocking_cards` (a Review news WATCH excluded, owner N-A).
    New picks, leads and the ETF held-group check keep this broad set.

    `ignore_news=True` skips news-only cards (critical_news / news WATCH): used
    by the risk-off de-risk pool and the Tune-up filter, where a headline alone
    must not move a protective trim off its beta-ranked name (D-D / D-I). The
    default is unchanged for every other caller.
    """
    return {
        _ticker(it)
        for it in (act_today or []) + (review_list or [])
        if not (ignore_news and is_news_only_card(it))
    } - {""}


def _card_label(item: dict, source: str) -> str:
    """Short, true label for the card that pauses an add. The PREFIX names the
    Home section the card actually renders in -- derived from `classify_bucket`
    (a Review-list trim sits in "Act Today", not "Review"); the suffix is derived
    from the card's own fields. Falls back to the bare section name."""
    act = item.get("action")
    probe = {**item, "_source": source}
    if source == "review" and not isinstance(act, dict):
        # classify_bucket reads a review card's action as a dict; a malformed
        # (string) action is read as its type rather than crashing the Brief.
        probe["action"] = {"type": str(act or "")}
    try:
        bucket = classify_bucket(probe)
    except Exception:
        bucket = ""
    prefix = {"act": "Act Today", "aware": "Monitoring"}.get(bucket, "Card")
    suffix = ""
    if source == "act":
        kind = str(item.get("kind", ""))
        suffix = (
            # B1: the stop is not a sale today (the card still pauses an add)
            "stop — watch the close" if conditional_exit.is_conditional(item)
            else "Sell before earnings" if kind == "sell_signal_exit"
            else "EXIT" if kind in EXIT_KINDS
            else "TRIM" if kind in TRIM_KINDS
            else "critical news" if kind == "critical_news"
            else "pre-mortem trigger" if kind == "premortem_triggered"
            else "macro event" if kind == "macro"
            else ""
        )
    else:
        atype = str(act.get("type", "")) if isinstance(act, dict) else ""
        head = str(item.get("headline") or "")
        if atype in _ACT_REVIEW_TYPES:
            suffix = "TRIM"
        elif atype == "TIGHTEN_ONLY":
            suffix = "tighten stop"
        elif head.startswith("earnings "):
            # "earnings in 2d (2026-10-17), weight 5.0%" -> "earnings in 2d"; a day-ahead
            # headline has no ISO date: "earnings in 3d: reports before Monday's (Dec 21) open, ..."
            suffix = head.split(" (", 1)[0].split(":", 1)[0]
        elif atype == "WATCH":
            suffix = "WATCH"
    return f"{prefix} · {suffix}" if suffix else prefix


def _probe_item(item: dict, source: str) -> dict:
    """Copy of `item` tagged with `_source`, with a malformed (non-dict) review
    `action` normalised exactly as `_card_label` does, so `_is_reduce` never
    raises on it."""
    probe = {**item, "_source": source}
    act = item.get("action")
    if source == "review" and not isinstance(act, dict):
        probe["action"] = {"type": str(act or "")}
    return probe


RISK_OFF_HOLD_LABEL = "Act Today · risk-off hold"   # a name whose next risk-off trim is held (C2)
TRIM_HOLD_LABEL = "Act Today · trim hold"           # a name whose fixed-percent trim is held (FixedPct C2)


def add_blocking_cards(
    act_today: list | None,
    review_list: list | None,
    sold_today: set | None = None,
    held: "set | list | tuple | None" = None,
    trim_held: "set | list | tuple | None" = None,
) -> dict[str, str]:
    """`{TICKER: label}` for every held name whose add-to-winner is paused by a
    card in today's Brief (or a sale today) -- the CARD half of the add gate.

    Broader than reduce calls (any Act Today card, including critical news; any
    Review card) but a Review NEWS WATCH (`watch_kind == "news"`) does NOT pause
    an add: news is an ENTRY decision (`entry_eligibility.check_news`), and the
    add card carries a note instead (owner decision N-A Option 2, 2026-10-18).
    First card per ticker wins (Act Today before Review); a sold-today ticker
    with no card gets "sold today". `held` (RiskOffCompoundsAcrossSessions C2): names whose next
    risk-off trim is held across sessions (no card, but the name stays add-paused); one with no
    card and no sale today gets `RISK_OFF_HOLD_LABEL`. `trim_held` (FixedPctTrimRepeatsAfterLog C2):
    names whose deterioration / profit-lock trim is held because sales since the name's last high
    already cover it (no card, the name stays add-paused); one with no card, no sale today and no
    risk-off hold gets `TRIM_HOLD_LABEL`. None (the default) changes nothing. Pure; safe on
    None/empty.
    """
    out: dict[str, str] = {}
    # A critical-news card never outranks a reduce card for the label: Home
    # folds the news card into the reduce card (`_reconcile_act`), so naming the
    # news card would point at a card that isn't on screen (chunk 7c).
    _news_labelled: set[str] = set()
    for src, items in (("act", act_today), ("review", review_list)):
        for it in (items or []):
            if src == "review" and it.get("watch_kind") == "news":
                continue
            t = _ticker(it)
            if not t:
                continue
            is_news = src == "act" and str(it.get("kind", "")) == "critical_news"
            if t not in out:
                out[t] = _card_label(it, src)
                if is_news:
                    _news_labelled.add(t)
            elif t in _news_labelled and _is_reduce(_probe_item(it, src)):
                out[t] = _card_label(it, src)
                _news_labelled.discard(t)
    for s in (sold_today or ()):
        t = str(s).upper()
        if t and t not in out:
            out[t] = "sold today"
    for h in (held or ()):
        t = str(h).upper()
        if t and t not in out:
            out[t] = RISK_OFF_HOLD_LABEL
    for h in (trim_held or ()):
        t = str(h).upper()
        if t and t not in out:
            out[t] = TRIM_HOLD_LABEL
    return out


def review_news_watch_by_ticker(review_list: list | None) -> dict[str, dict]:
    """`{TICKER: card}` for Review negative-news WATCH cards (the cards that
    `add_blocking_cards` deliberately skips), first per ticker. Pure."""
    out: dict[str, dict] = {}
    for it in (review_list or []):
        if it.get("watch_kind") == "news":
            t = _ticker(it)
            if t and t not in out:
                out[t] = it
    return out


def suppress_orphans_under_reduce_call(
    orphans: list[dict] | None, reduce_calls: dict[str, dict] | None
) -> tuple[list[dict], list[dict]]:
    """Split Orphan Conviction candidates into (actionable, suppressed).

    An orphan (high conviction, underweight -> "size up") that also carries an
    active Reduce/Exit call from today's Brief is a direct contradiction — same
    ticker-matching canon as `reduce_call_items`. Suppressed items carry the
    reduce call under "_reduce_call" so the caller can render an explanation
    (never silently filter — CLAUDE.md UI-suppression rule). Pure; safe on
    None/empty.
    """
    actionable: list[dict] = []
    suppressed: list[dict] = []
    for o in orphans or []:
        rc = (reduce_calls or {}).get(str(o.get("Ticker", "")).upper())
        if rc:
            suppressed.append({**o, "_reduce_call": rc})
        else:
            actionable.append(o)
    return actionable, suppressed

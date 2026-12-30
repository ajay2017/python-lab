"""State 🏠 Grow Today's same-day hold on a buy page (group 4 chunk C3, spec
c:/tmp/lane_c/group4/spec_v2.md section 4; owner answers Q1-Q4 2026-12-30).

DARK: nothing imports this yet. Chunk C4 wires it into `buy_decision.decide` as its LAST step, so a name
Grow Today holds today is not sized on 📈 Analysis / 🏠 Research / the relays / the 📄 report just
because the page's own read of the same name came out differently.

  decide(grow, ticker, ...)   what Grow Today's memo says about the ticker: not_read / none / firm
  apply(decision, grow_dec)   the page's decision with Grow's hold applied (a NEW dict)

Which of Grow's lists the page may state (every `watchlist_lane.VETO_KEYS` key is in exactly one class,
pinned by a class test):

  MARKET_READ        market facts about the name: stand on a same-ET-day memo at any epoch (a trade
                     does not change them). Composite and trend are market facts too.
  BOOK_READ          decided from the whole book (sector / beta / correlated group): stand only at the
                     memo's own epoch with the book CURRENT, else the page's own fit / group steps decide.
  ABSTENTION_LISTS   a check that couldn't run on Grow's side: never read; the page runs that check on
                     its own read (owner Q1: a Grow "couldn't check" lets the page decide).
  PAGE_SKIP          never read: `price_held_picks` (F-390: the page applies its own price-dispute /
                     stretch / R:R legs), `etf_screened_out` (a fund's holds belong to the fund bar),
                     `flat_day_held` (retired; always empty).

Order and collapse (spec 4.4): the Grow step runs LAST. A page FIRM hold of the same family collapses
Grow's leg (one reason, one number: the page's); otherwise Grow's hold binds, except that a same-day
sell (`sold_today`) binds first. The hold is a `grow_held` hold with `same_check` None, so the banner
never says the verdict "stands on its own numbers" beside it.

Pure: no I/O, no clock (`today` and the stamps come in as arguments), no streamlit; never raises (a crash
is logged with its traceback, then the "no Grow leg" result); inputs are never mutated. Imports ONLY
`grow_veto_kind`, `watchlist_lane`, `tone_freshness`, `score_text` and `constants`: not
`entry_eligibility` (it imports this module in C4), `analysis_fit_hold`, `redeploy_buy_check`,
`stale_withhold`, `buy_decision` or `journal_read`, so the page check names below are plain strings,
pinned to their producers by tests/test_grow_page_hold.py. Decision-bearing, so a `_GATE_FILES` member.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime

from stock_analyzer import grow_veto_kind, score_text, tone_freshness, watchlist_lane
from stock_analyzer.constants import EARNINGS_IMMINENT_DAYS, NEWS_SENTIMENT_NEGATIVE

_log = logging.getLogger(__name__)

# The check name of Grow's hold on a page. The same string as `redeploy_buy_check.CHECK_GROW_HELD`
# (pinned equal by the test; that module can't be imported here).
CHECK_GROW_HELD = "grow_held"
# The journal's same-day-sell check (`journal_read.CHECK_SOLD_TODAY`, pinned equal by the test).
_SOLD_TODAY = "sold_today"

# ── which of Grow's lists the page states ──────────────────────────────────────────────────────
MARKET_READ = frozenset({
    "macro_blocked_picks", "earnings_waiting", "news_skipped", "deterioration_held_picks",
    "composite_skipped", "trend_held_picks",
})
BOOK_READ = frozenset({
    "sector_blocked_picks", "beta_blocked_picks", "group_held_picks", "group_held_adds",
    "group_held_other",
})
ABSTENTION_LISTS = frozenset({
    "sector_unknown_picks", "beta_unknown_picks", "fit_unpriced_picks", "earnings_unknown_picks",
    "deterioration_unread_picks",
})
PAGE_SKIP = frozenset({"price_held_picks", "etf_screened_out", "flat_day_held"})

# ── families (spec 4.4) ────────────────────────────────────────────────────────────────────────
F_COMPOSITE, F_NEWS, F_VERDICT, F_EARNINGS, F_MACRO = "composite", "news", "verdict", "earnings", "macro"
F_CHART, F_TREND, F_SECTOR, F_BETA, F_GROUP = "chart", "trend", "sector", "beta", "group"
_FAMILIES = frozenset({F_COMPOSITE, F_NEWS, F_VERDICT, F_EARNINGS, F_MACRO, F_CHART, F_TREND,
                       F_SECTOR, F_BETA, F_GROUP})

_FAMILY_OF_BUCKET = {
    "composite_skipped": F_COMPOSITE, "earnings_waiting": F_EARNINGS, "macro_blocked_picks": F_MACRO,
    "deterioration_held_picks": F_CHART, "trend_held_picks": F_TREND,
    "sector_blocked_picks": F_SECTOR, "beta_blocked_picks": F_BETA,
    "group_held_picks": F_GROUP, "group_held_adds": F_GROUP, "group_held_other": F_GROUP,
}
_NEWS_GATE = "G-30"       # the negative-news skip is the only news_skipped item with a number of its own
_NEWS_CHECK = "news"
# The bear-day tone label (`daily_briefing`'s bear return and `watchlist_lane.email_gate` read it as a
# plain string; no shared constant exists, so the test pins this equal to both).
_TONE_BEAR = "bear"

# The page's own checks of the same family. FIRM: a hold of the same call collapses Grow's leg.
# ABSTAIN: the page couldn't run that check (Grow binds, and the reason says so). Plain strings pinned
# to their producers (entry_eligibility checks, own_chart_hold / trend_hold / group_cap constants, the
# real `analysis_fit_hold.hold` output per `watchlist_advisor.portfolio_fit_hold` kind) by the class test.
PAGE_FIRM_CHECKS = {
    F_COMPOSITE: frozenset(),     # the page's label is Buy / Strong Buy, else no entry check runs
    F_VERDICT: frozenset(),
    F_NEWS: frozenset({"news"}),
    F_EARNINGS: frozenset({"earnings"}),
    F_MACRO: frozenset({"macro"}),
    F_CHART: frozenset({"deterioration"}),
    F_TREND: frozenset({"trend"}),
    F_SECTOR: frozenset({"fit_sector"}),
    F_BETA: frozenset({"fit_beta"}),
    F_GROUP: frozenset({"group"}),
}
PAGE_ABSTAIN_CHECKS = {
    F_COMPOSITE: frozenset(),
    F_VERDICT: frozenset(),
    F_NEWS: frozenset(),          # the page's news "couldn't check" is an `unchecked` note, not a hold
    F_EARNINGS: frozenset({"earnings_unknown"}),
    F_MACRO: frozenset({"macro_unread", "macro_unknown_sector"}),
    F_CHART: frozenset({"deterioration_unread"}),
    F_TREND: frozenset({"trend_unread"}),
    F_SECTOR: frozenset({"fit_sector_unknown", "fit_unknown", "fit_unpriced", "fit_check_failed"}),
    F_BETA: frozenset({"fit_beta_unknown", "fit_unknown", "fit_check_failed"}),
    F_GROUP: frozenset({"group_unmeasured", "group_unread"}),
}

# family -> the 📄 report row keys a page "pass" in that family is re-stated under (C4 reads this; one
# table, spec 9.3). A composite or verdict hold has no page row of its own.
REPORT_ROW_KEYS = {
    F_NEWS: ("news",), F_EARNINGS: ("earnings",), F_MACRO: ("macro",), F_TREND: ("trend",),
    F_CHART: ("deterioration",), F_SECTOR: ("fit",), F_BETA: ("fit",), F_GROUP: ("group",),
    F_COMPOSITE: (), F_VERDICT: (),
}

# What a hold clears on when the item carries no `clears_when` of its own. Bare conditions: the Analysis
# banner prints "Clears when: {x}." so none starts with "when " (redeploy's table does, and is not copied).
_CLEARS_DEFAULT = {
    "macro_blocked_picks": "the release is out",
    "sector_blocked_picks": "the sector is back under its hard cap",
    "earnings_waiting": "the earnings report is out",
    "news_skipped": "its news and signals no longer conflict",
    "deterioration_held_picks": "its own chart no longer reads EXIT",
    "composite_skipped": "🏠 Grow Today's next build scores it at or above the buy line",
}
_CLEARS_FALLBACK = "🏠 Grow Today no longer holds it"

_STANDS = "Grow's read stands for today"
_CRASH_CLAUSE = "; this page's own checks couldn't run"
_WHY_CRASH = "the check crashed"


# ── small readers ──────────────────────────────────────────────────────────────────────────────
def _tk(v) -> "str | None":
    return v.strip().upper() or None if isinstance(v, str) else None


def _num(v) -> "float | None":
    """A real, finite number (bool / NaN / inf / None / str are not)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _int(v) -> "int | None":
    n = _num(v)
    return int(n) if n is not None and n == int(n) else None


def _text(v) -> "str | None":
    return v.strip() if isinstance(v, str) and v.strip() else None


def _epoch_ok(memo_epoch, epoch) -> bool:
    return (isinstance(memo_epoch, int) and not isinstance(memo_epoch, bool)
            and isinstance(epoch, int) and not isinstance(epoch, bool) and memo_epoch == epoch)


def _clock(iso) -> "str | None":
    try:
        return tone_freshness.clock_text(datetime.fromisoformat(iso))
    except Exception:
        return None


def _grow_read(iso) -> str:
    c = _clock(iso)
    return f"🏠 Grow Today's {c} read" if c else "🏠 Grow Today's read today"


def _page_read(iso) -> str:
    c = _clock(iso)
    return f"this page's {c} read" if c else "this page's read"


def _score(v) -> "str | None":
    n = _num(v)
    return score_text.composite_score_text(n) if n is not None else None


def _avg_text(x) -> str:
    """A news average as signed text that is never on the other side of `NEWS_SENTIMENT_NEGATIVE` from
    the value. Two decimals, unless that text equals or crosses the bar; then three decimals cut toward
    the value's own side (a pass rounds up, a hold rounds down), as `composite_score_text` floors: so a
    value just above the bar still reads above it, one just below still reads below it, and the bar
    itself prints to three decimals. Callers pass a finite number."""
    bar = NEWS_SENTIMENT_NEGATIVE
    held = x <= bar
    two = f"{x:+.2f}"
    v = float(two)
    if v != bar and (v <= bar) == held:
        return two
    t = x * 1000
    c = math.floor(t) if held else math.ceil(t)
    r = round(t)                       # a value that sits on the three-decimal grid prints as itself
    if abs(t - r) < 1e-9 and ((r / 1000 <= bar) == held):
        c = r
    return f"{c / 1000:+.3f}"


def _plural(n: int, one: str) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {one}s"


def _checks(decision, key) -> "list[str]":
    """The `check` names of the dict entries in decision[key] (a hold list or a note list)."""
    v = decision.get(key)
    if not isinstance(v, (list, tuple)):
        return []
    return [h.get("check") for h in v if isinstance(h, dict) and isinstance(h.get("check"), str)]


def _family(bucket, item) -> str:
    if bucket == "news_skipped":
        return F_NEWS if isinstance(item, dict) and item.get("gate_id") == _NEWS_GATE else F_VERDICT
    return _FAMILY_OF_BUCKET[bucket]


# ── decide ─────────────────────────────────────────────────────────────────────────────────────
def decide(grow, ticker, *, memo_date, today, memo_epoch, epoch, book_current, built_at_iso) -> dict:
    """What Grow Today's memo says about `ticker`. Always a dict:

      {"state": "not_read", "why": ...}  `grow` isn't a dict, the memo isn't dated `today` (ET), or the
                                         name's only firm item is in a BOOK list and `book_current` isn't
                                         True / the memo's epoch isn't `epoch`;
      {"state": "none"}                  a fresh read with no firm, read, non-skipped item for the name
                                         (`"day_hold": True` added when Grow's whole-day `entry_hold` is
                                         set or its tone is bear: its lists are emptied, so "none" there is a held day, not
                                         "Grow doesn't hold it");
      {"state": "firm", "bucket", "family", "phrase", "item", "built_at_iso"}
                                         the FIRST firm, fresh, read item in `VETO_KEYS` order (a later
                                         firm item is still read when an earlier list holds only an
                                         abstention or a skipped class for the name).

    `memo_date` is the memo's ET build date; `today` an ET date; `book_current` True only when the
    page's book state is CURRENT (computed by the caller). Never raises."""
    try:
        return _decide(grow, ticker, memo_date, today, memo_epoch, epoch, book_current, built_at_iso)
    except Exception:
        _log.exception("grow_page_hold.decide crashed for %r", ticker)
        return {"state": "not_read", "why": _WHY_CRASH}


def _decide(grow, ticker, memo_date, today, memo_epoch, epoch, book_current, built_at_iso) -> dict:
    if not isinstance(grow, dict):
        return {"state": "not_read", "why": "🏠 Home's list isn't readable"}
    iso = getattr(today, "isoformat", None)
    if not callable(iso) or not isinstance(memo_date, str) or memo_date[:10] != iso()[:10]:
        return {"state": "not_read", "why": "🏠 Home's list isn't from today"}
    want = _tk(ticker)
    if want is None:
        return {"state": "not_read", "why": "no ticker"}
    # a held day: the whole-day entry hold, then a bear tone (the order of `watchlist_lane.email_gate`);
    # its lists are emptied, so an unreadable list there is still the day hold
    day_hold = isinstance(grow.get("entry_hold"), dict) or grow.get("tone") == _TONE_BEAR
    if not day_hold and watchlist_lane.grow_vetoes(grow) is None:
        # a list Grow couldn't build says nothing about the name; never read it as "Grow doesn't hold it"
        return {"state": "not_read", "why": "🏠 Grow Today's lists aren't readable"}
    book_fresh = book_current is True and _epoch_ok(memo_epoch, epoch)
    book_item_unread = False
    for key in watchlist_lane.VETO_KEYS:
        if key not in MARKET_READ and key not in BOOK_READ:
            continue
        items = grow.get(key)
        if not isinstance(items, (list, tuple)):
            continue
        for it in items:
            if not (isinstance(it, dict) and _tk(it.get("ticker")) == want):
                continue
            call, phrase = grow_veto_kind.classify(key, it)
            if call != grow_veto_kind.NOT_TODAY:
                continue                       # a per-item abstention: the page decides (Q1)
            if key in BOOK_READ and not book_fresh:
                book_item_unread = True        # decided on another book: the page's fit / group decide
                continue
            return {"state": "firm", "bucket": key, "family": _family(key, it), "phrase": phrase,
                    "item": dict(it), "built_at_iso": built_at_iso}
    if book_item_unread:
        return {"state": "not_read",
                "why": "🏠 Home's list was decided on a different book than this page reads"}
    return {"state": "none", "day_hold": True} if day_hold else {"state": "none"}


# ── apply ──────────────────────────────────────────────────────────────────────────────────────
def _copy(decision: dict) -> dict:
    out = dict(decision)
    for k in ("holds", "unchecked", "passed"):
        if isinstance(out.get(k), list):
            out[k] = list(out[k])
    return out


def _grow_page(state, bucket=None, family=None, reason=None, read_text=None, day_hold=False) -> dict:
    return {"state": state, "bucket": bucket, "family": family, "reason": reason,
            "read_text": read_text, "day_hold": day_hold is True}


def apply(decision, grow_dec, *, page_facts=None) -> dict:
    """The page decision with Grow Today's hold applied (a NEW dict; the inputs are never mutated).

    Runs only when ``decision["entry_checked"]`` is True (a not-held Buy / Strong Buy whose check ran or
    crashed); otherwise a copy, unchanged. Always sets ``grow_page`` = {state, bucket, family, reason,
    read_text, day_hold} (state: held / same_as_page / none / not_read) so the 📄 report can state it; an
    absent key means the step didn't run. A `not_read` carries `decide`'s cause in ``reason`` (the
    crash path says "the check crashed"); `day_hold` is True for a "none" read on a day Grow's
    whole-day `entry_hold` held. Idempotent: a decision that already carries a `grow_held` hold comes
    back as a copy, unchanged. A firm Grow hold of a family the page's own FIRM hold already states
    -> `same_as_page`, nothing else changes. Otherwise Grow's `grow_held` hold is inserted: right behind
    the last `sold_today` hold when there is one (a same-day sell binds first; `hold` stays), else in
    FRONT of the page's holds and becomes `hold` (a crashed page check takes the same prepend);
    `offer_size` False, `reason_if_no_size` the binding hold's reason, the page's own holds stay.

    `page_facts`: {"composite": the page bundle's composite total or None, "earn_days": days to the
    page's next earnings or None, "read_at": the bundle's `fetched_at` ISO stamp or None, "label":
    optional page verdict label (else the decision's own)}. Never raises: a crash is logged and the
    decision comes back with ``grow_page`` not_read."""
    if not isinstance(decision, dict):
        return decision
    try:
        return _apply(decision, grow_dec, page_facts)
    except Exception:
        _log.exception("grow_page_hold.apply crashed")
        try:
            out = _copy(decision)
            out["grow_page"] = _grow_page("not_read", reason=_WHY_CRASH)
            return out
        except Exception:
            return decision


def _apply(decision: dict, grow_dec, page_facts) -> dict:
    out = _copy(decision)
    if out.get("entry_checked") is not True:
        return out
    if CHECK_GROW_HELD in _checks(out, "holds"):
        return out                             # already applied: never a second Grow hold
    gd = grow_dec if isinstance(grow_dec, dict) else {}
    state = gd.get("state")
    family = gd.get("family")
    if state == "none":
        out["grow_page"] = _grow_page("none", day_hold=gd.get("day_hold"))
        return out
    if state != "firm" or not isinstance(family, str) or family not in _FAMILIES:
        out["grow_page"] = _grow_page("not_read", reason=_text(gd.get("why")))
        return out
    bucket = gd.get("bucket") if isinstance(gd.get("bucket"), str) else None
    read_text = _grow_read(gd.get("built_at_iso"))
    if any(c in PAGE_FIRM_CHECKS[family] for c in _checks(out, "holds")):
        out["grow_page"] = _grow_page("same_as_page", bucket, family, None, read_text)
        return out
    facts = page_facts if isinstance(page_facts, dict) else {}
    hold = _build_hold(gd, out, facts)
    raw = out.get("holds")
    holds = list(raw) if isinstance(raw, (list, tuple)) else []
    sold = [i for i, h in enumerate(holds)
            if isinstance(h, dict) and h.get("check") == _SOLD_TODAY]
    if sold:
        holds.insert(sold[-1] + 1, hold)       # a same-day sell binds first; `hold` stays as it is
        binding = out.get("hold") if isinstance(out.get("hold"), dict) else holds[sold[-1]]
        if isinstance(binding, dict) and binding.get("reason"):
            out["reason_if_no_size"] = binding["reason"]
    else:
        holds.insert(0, hold)
        out["hold"] = hold
        out["reason_if_no_size"] = hold["reason"]
    out["holds"] = holds
    out["offer_size"] = False
    out["grow_page"] = _grow_page("held", bucket, family, hold["reason"], read_text)
    return out


def _clears(bucket, item) -> str:
    """The item's own `clears_when` without a leading "when " (and trailing full stop), else the list's
    default. Always a bare condition."""
    own = _text(item.get("clears_when")) if isinstance(item, dict) else None
    if own:
        t = own.rstrip(".").strip()
        low = t.lower()
        if low == "when":
            t = ""
        elif low.startswith("when "):
            t = t[5:].strip()
        if t:
            return t
    return _CLEARS_DEFAULT.get(bucket, _CLEARS_FALLBACK)


def _build_hold(gd: dict, decision: dict, facts: dict) -> dict:
    bucket = gd.get("bucket") if isinstance(gd.get("bucket"), str) else None
    item = gd.get("item")
    if not isinstance(item, dict):
        item = {}
    return {"check": CHECK_GROW_HELD, "gate_id": None, "reason": _reason(gd, item, decision, facts),
            "clears_when": _clears(bucket, item), "gate_value": None, "gate_threshold": None,
            "same_check": None, "bucket": bucket}


def _abstained(family, decision) -> bool:
    if any(c in PAGE_ABSTAIN_CHECKS[family] for c in _checks(decision, "holds")):
        return True
    return family == F_NEWS and _NEWS_CHECK in _checks(decision, "unchecked")


def _page_news_note(decision) -> "tuple[int, float] | None":
    """The page's news PASS note as (headline count, average), when it carries both."""
    v = decision.get("passed")
    for p in (v if isinstance(v, (list, tuple)) else []):
        if isinstance(p, dict) and p.get("check") == _NEWS_CHECK:
            n, c = _int(p.get("n")), _num(p.get("compound"))
            if n is not None and n > 0 and c is not None:
                return n, c
    return None


def _reason(gd: dict, item: dict, decision: dict, facts: dict) -> str:
    """The hold's reason (spec 4.6), no trailing full stop (the banner adds its own)."""
    family = gd["family"]
    read = _grow_read(gd.get("built_at_iso"))
    page = _page_read(facts.get("read_at"))
    phrase = _text(gd.get("phrase")) or grow_veto_kind.UNKNOWN_PHRASE
    crashed = decision.get("crashed") is True
    b = _score(facts.get("composite"))

    if family == F_COMPOSITE:
        a = _score(item.get("composite_score"))
        if a is not None:
            if b is not None:
                return (f"{read} scored it {a}, under the buy line; {page} scores {b}. {_STANDS}")
            return f"{read} scored it {a}, under the buy line. {_STANDS}"
        return _generic(read, phrase, "", _clause(F_COMPOSITE, crashed, decision))

    if family == F_NEWS:
        g = _num(item.get("gate_value"))
        inner = phrase + (f", avg {_avg_text(g)}" if g is not None else "")
        if crashed:
            p_ = _CRASH_CLAUSE
        elif _page_news_note(decision) is not None:
            n, c = _page_news_note(decision)
            p_ = f"; {page} averages {_avg_text(c)} across {_plural(n, 'headline')}"
        elif _NEWS_CHECK in _checks(decision, "unchecked"):
            p_ = "; this page couldn't check its headlines"
        else:
            p_ = ""
        return _generic(read, inner, p_, "")

    if family == F_EARNINGS:
        k = _int(item.get("earn_days"))
        if k is not None and k >= 0:
            when = "earnings today" if k == 0 else f"earnings in {_plural(k, 'day')}"
            inner = f"{when}: it waits for the post-print setup"
        else:
            inner = phrase
        if crashed:
            p_ = _CRASH_CLAUSE
        elif any(c in PAGE_ABSTAIN_CHECKS[F_EARNINGS] for c in _checks(decision, "holds")):
            p_ = "; this page couldn't confirm its next earnings date"
        else:
            d = _int(facts.get("earn_days"))
            if d is not None and d > EARNINGS_IMMINENT_DAYS:
                p_ = f"; {page} has them in {_plural(d, 'day')}"
            elif d is not None and d < 0:
                p_ = f"; {page} has the report already out"
            else:
                p_ = ""
        return _generic(read, inner, p_, "")

    if family == F_VERDICT:
        label = _text(decision.get("label")) or _text(facts.get("label"))
        rated = " ".join(x for x in (label, b) if x)
        if rated:
            return f"{read} holds it ({phrase}); {page} rates it {rated}. {_STANDS}"
        return _generic(read, phrase, "", _clause(F_VERDICT, crashed, decision))

    return _generic(read, phrase, "", _clause(family, crashed, decision))


def _clause(family, crashed, decision) -> str:
    """The generic template's page clause: a crashed page check, or the same-family abstention."""
    if crashed:
        return _CRASH_CLAUSE
    return "; this page couldn't run that check" if _abstained(family, decision) else ""


def _generic(read: str, inner: str, p_: str, clause: str) -> str:
    return f"{read} holds it ({inner}){p_ or clause}. {_STANDS}"

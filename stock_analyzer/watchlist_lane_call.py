"""What the Watchlist lane CALLED on each Enter Now name that day, as one vocabulary with two readers.

The Enter Now capture (`headless_alert_engine.compute_watchlist_entries`) writes EVERY ENTER_NOW card, held
or not, whether or not the morning email then listed it (the email applies Grow Today's holds after the
capture: C5a). `recommendations.lane_call` / `recommendations.email_call` (text, nullable) record what the
lane did with the name, so two readers can ask two different questions of ONE fact:

  D-B (the "newly Ready" diff, `prior_called`): did the email already CALL this name yesterday? A name the
      email left out (Grow Today held it, or a check couldn't run) is not "seen": it is a new entry today.
      A `buy` tag counts as called only when that day's allocations sized the name (the capture tags a
      name `buy` before the budget runs, so a name shown without a size was not called a buy). A name that
      was already Ready the day before is tagged `still_ready` instead: the cron never sizes it, so the
      no-size rule must not apply to it (it reads seen with no allocation).
  Grading (`entry_call_action.not_entry_call_reason`, `self_track_record.classify_buys`): did the app call
      this name that day? A name Grow Today held is "Bought while held"; a name whose Grow read or checks
      couldn't run is shown apart, never graded for or against the owner.

The two questions classify the same value differently (`held`, `protective` and `sold_today` are SEEN for
D-B but are not calls for grading), so every value carries BOTH projections in ONE table (`CLASSES`), and a
class test pins that every value has both.

Columns. `lane_call` is the grading tag; `email_call` is the CRON's call, written by the cron (with the
same value). The 📋 Watchlist page (lane A, later) writes only `lane_call`, from its own decision. When the
page wrote a day's row first (ON CONFLICT DO NOTHING keeps it), the cron's column-scoped, upgrade-only
UPDATE (`db.update_enter_now_email_call`) fills `email_call`, so D-B always reads the cron's call.

Regime. Both NULL = a legacy row (before this column): graded as a call, read as seen. `email_call` NULL
with `lane_call` set = the cron never saw the name that day (a page-only row).

Never write NULL after ship: `capture_lane_call` always returns a vocabulary value, and a failure inside it
is `grow_unread`. The tag values are vocabulary, not policy values (no constants.py entry).

Pure: no Streamlit, no DB, no clock. Imports `watchlist_lane` (`email_gate`, `VETO_KEYS`,
`WATCHLIST_SOURCE`); `watchlist_lane` must never import this module.
"""
from __future__ import annotations

from stock_analyzer import watchlist_lane

# ── vocabulary ───────────────────────────────────────────────────────────────
# Cron values (written by `capture_lane_call`, to both columns).
BUY = "buy"                       # the email / Home lane offers the name (a NEW entry, sized or not)
STILL_READY = "still_ready"       # clear today and already Ready yesterday: the "Still Ready" line, never sized
SCANNER_GO = "scanner_go"         # Grow Today's own Go pick today (already announced as its pick)
HELD = "held"                     # already a holding
PROTECTIVE = "protective"         # under an EXIT / TRIM / RISK_OFF call today
SOLD_TODAY = "sold_today"         # sold today
GROW_DAY_HELD = "grow_day_held"   # Grow Today's day hold (entry_hold / bear tone)
GROW_VETOED = "grow_vetoed"       # a firm Grow Today per-name veto
GROW_ABSTAINED = "grow_abstained"  # a Grow Today abstention (a check couldn't run for the name)
GROW_UNREAD = "grow_unread"       # Grow Today's holds couldn't be read at capture
UNCHECKED = "unchecked"           # a suppressing read failed (sell calls, trades, the prior-day list)
# Page values (lane A, later; written only to `lane_call`, from the page's own decision).
PAGE_BUY = "page_buy"
PAGE_NOT_BUY = "page_not_buy"
PAGE_NO_DECISION = "page_no_decision"

# D-B classes: the email already called the name (seen) or did not (not_called); a page value is judged
# by the regime rule in `prior_called`.
DB_SEEN = "seen"
DB_NOT_CALLED = "not_called"
DB_PAGE = "page"
# Grading classes.
GRADE_CALL = "call"            # an entry call
GRADE_NOT_CALL = "not_call"    # not an entry call (already shown as held / protective / sold, or the page said no)
GRADE_HELD = "held"            # Grow Today held it: a buy of it is "Bought while held"
GRADE_COVERAGE = "coverage"    # no decision (a read couldn't run, or Grow abstained): shown, never graded

# value -> (D-B class, grading class). The ONE table; every other view is derived from it.
CLASSES: dict = {
    BUY:              (DB_SEEN,       GRADE_CALL),
    STILL_READY:      (DB_SEEN,       GRADE_CALL),
    SCANNER_GO:       (DB_SEEN,       GRADE_CALL),
    HELD:             (DB_SEEN,       GRADE_NOT_CALL),
    PROTECTIVE:       (DB_SEEN,       GRADE_NOT_CALL),
    SOLD_TODAY:       (DB_SEEN,       GRADE_NOT_CALL),
    GROW_DAY_HELD:    (DB_NOT_CALLED, GRADE_HELD),
    GROW_VETOED:      (DB_NOT_CALLED, GRADE_HELD),
    GROW_ABSTAINED:   (DB_NOT_CALLED, GRADE_COVERAGE),
    GROW_UNREAD:      (DB_NOT_CALLED, GRADE_COVERAGE),
    UNCHECKED:        (DB_NOT_CALLED, GRADE_COVERAGE),
    PAGE_BUY:         (DB_PAGE,       GRADE_CALL),
    PAGE_NOT_BUY:     (DB_PAGE,       GRADE_NOT_CALL),
    PAGE_NO_DECISION: (DB_PAGE,       GRADE_COVERAGE),
}
PAGE_VALUES = frozenset(v for v, (d, _g) in CLASSES.items() if d == DB_PAGE)
CRON_VALUES = frozenset(CLASSES) - PAGE_VALUES
SEEN_VALUES = frozenset(v for v, (d, _g) in CLASSES.items() if d == DB_SEEN)
NOT_CALLED_VALUES = frozenset(v for v, (d, _g) in CLASSES.items() if d == DB_NOT_CALLED)
# A stored NOT-called email_call may be upgraded only to one of these (a name the email then DID call);
# never to held / protective / sold_today (the owner's later buy or sale must not look like an email call),
# and never to still_ready: a name held at 09:45 and Still Ready-clear at 10:45 was carried by no email.
UPGRADE_TARGET_VALUES = frozenset(v for v in SEEN_VALUES if CLASSES[v][1] == GRADE_CALL) - {STILL_READY}

# Grow Today's abstentions: a per-name check couldn't run. Every other `VETO_KEYS` list is a firm veto.
GROW_ABSTAIN_KEYS = ("sector_unknown_picks", "beta_unknown_picks", "fit_unpriced_picks",
                     "earnings_unknown_picks", "price_held_picks",
                     # D1 C3: its own chart couldn't be read (`deterioration_held_picks`, a read of
                     # EXIT, is a FIRM veto)
                     "deterioration_unread_picks")


def db_class(value) -> "str | None":
    """The D-B class of a (normalized) tag, or None for an unknown value."""
    c = CLASSES.get(normalize_tag(value))
    return None if c is None else c[0]


def grade_class(value) -> "str | None":
    """The grading class of a (normalized) tag, or None for an unknown value."""
    c = CLASSES.get(normalize_tag(value))
    return None if c is None else c[1]


def normalize_tag(v) -> "str | None":
    """A stored tag as a stripped lower-case string. None / NaN / pd.NA / a non-string / blank -> None.
    "nan" and "none" are NOT tags: they stay the literal text and read as unknown values."""
    if not isinstance(v, str):
        return None
    s = v.strip().lower()
    return s or None


def _norm_tk(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _tickset(v) -> set:
    if v is None:
        return set()
    if isinstance(v, dict):
        v = v.keys()
    try:
        return {t for t in (_norm_tk(x) for x in v) if t}
    except TypeError:
        return set()


def _firm_veto_names(grow) -> set:
    """Tickers named by any FIRM veto list (`VETO_KEYS` minus `GROW_ABSTAIN_KEYS`), read exactly as
    `watchlist_lane.grow_vetoes` reads each list: a key that isn't a list is skipped (an absent group
    key), each item a dict with a ticker."""
    out: set = set()
    if not isinstance(grow, dict):
        return out
    for key in watchlist_lane.VETO_KEYS:
        if key in GROW_ABSTAIN_KEYS:
            continue
        lst = grow.get(key)
        if not isinstance(lst, list):
            continue
        for it in lst:
            tk = _norm_tk(it.get("ticker")) if isinstance(it, dict) else ""
            if tk:
                out.add(tk)
    return out


def capture_lane_call(ticker, *, held, scanner_go, protective_ok, protective, sold_ok, sold,
                      prior_ok, gate, grow, prior_seen=None) -> str:
    """The tag for one captured Enter Now name; first match wins:

      held (a holding) -> scanner_go -> protective (the read worked and the name is under an EXIT / TRIM /
      RISK_OFF call) -> sold_today (the read worked and the name was sold today) -> grow_day_held (the gate
      is held) -> grow_vetoed / grow_abstained (the gate is ok and the name is in its vetoes: firm when any
      firm `VETO_KEYS` list names it, else an abstention) -> unchecked (a suppressing read failed: sell
      calls, trades, or the prior-day list) -> grow_unread (the gate is unread, or not a dict) ->
      still_ready (it would be `buy` and the ticker is in `prior_seen`) -> buy.

    `prior_seen` is the engine's `prior_tickers` (the names Ready yesterday, a ticker collection; None =
    unknown, which leaves `buy` as it was). It is read only in the FINAL step: every earlier match wins as
    before. The cron sizes only the pick and the NEW entries, so a Still Ready name has no allocation; the
    `still_ready` tag keeps tomorrow's no-size rule (`prior_called`) from calling it new again.

    `gate` is `watchlist_lane.email_gate(grow)`, the same pure call on the same dict the cron's C5a filter
    uses, so the tag and the email can't disagree. `held` / `scanner_go` / `protective` / `sold` are
    ticker collections; `prior_ok` is whether the prior-day RECS read worked (a failed allocations read
    degrades the diff, it never makes today's capture `unchecked`). The journal ("trades") leg of
    `unchecked` can't fire in production (an unreadable journal leaves no qualifying names). A Grow veto
    outranks `unchecked`: a firm veto on a day a read failed is still a Grow hold for grading.
    Never raises: an internal error is `grow_unread`."""
    try:
        tk = _norm_tk(ticker)
        if tk in _tickset(held):
            return HELD
        if tk in _tickset(scanner_go):
            return SCANNER_GO
        if protective_ok and tk in _tickset(protective):
            return PROTECTIVE
        if sold_ok and tk in _tickset(sold):
            return SOLD_TODAY
        state = gate.get("state") if isinstance(gate, dict) else None
        if state == watchlist_lane.STATE_HELD:
            return GROW_DAY_HELD
        if state == watchlist_lane.STATE_OK:
            raw = gate.get("vetoes")
            if not isinstance(raw, (set, frozenset, list, tuple)):
                state = None                 # an ok gate whose vetoes can't be read is unread (fail closed)
            elif tk in _tickset(raw):
                return GROW_VETOED if tk in _firm_veto_names(grow) else GROW_ABSTAINED
        if not protective_ok or not sold_ok or not prior_ok:
            return UNCHECKED
        if state != watchlist_lane.STATE_OK:
            return GROW_UNREAD
        if prior_seen is not None and tk in _tickset(prior_seen):
            return STILL_READY
        return BUY
    except Exception:
        return GROW_UNREAD


def email_call_for(lane_call) -> str:
    """The `email_call` the cron writes for a captured name: the same value as its `lane_call`
    (the columns differ in WHO writes them, not in what the cron says). Its own function so the column's
    meaning is explicit. Never NULL: an unreadable tag is `grow_unread`."""
    return normalize_tag(lane_call) or GROW_UNREAD


def d_b_log_line(not_called, unknown, *, today_new=None) -> "str | None":
    """The cron's one log line for D-B: the names that are new today because yesterday's email did not
    call them, with the tag, plus any unknown tag values read as seen. None when there is nothing to say.

    `today_new` (an iterable of tickers, any case; None = no filter): only a not-called name that is ALSO
    new today (in this run's new entries) is listed, so the line never calls a name "new today" that isn't
    Ready today. The unknown-tag part is not filtered. An entry with a `why` prints it after the tag
    (`X (buy, no size)`)."""
    parts = []
    keep = None if today_new is None else {_norm_tk(t) for t in today_new}
    if isinstance(not_called, list) and not_called:
        rows = [r for r in not_called if isinstance(r, dict)
                and (keep is None or _norm_tk(r.get("ticker")) in keep)]
        if rows:
            parts.append("watchlist D-B: new today because yesterday's email did not call them: "
                         + ", ".join(f"{r.get('ticker')} ({r.get('lane_call')}"
                                     + (f", {r['why']}" if r.get("why") else "") + ")" for r in rows))
    if isinstance(unknown, list) and unknown:
        parts.append("unknown call values read as seen: "
                     + ", ".join(f"{r.get('ticker')} ({r.get('value')})" for r in unknown
                                 if isinstance(r, dict)))
    return "; ".join(parts) if parts else None


def _truthy_held(v) -> bool:
    """`already_held` as the D-B reader sees it: any truthy value (a NaN reads truthy, which is the safe
    direction: a held name is seen). None -> False."""
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip().lower() not in ("", "false", "f", "0", "no")
    try:
        return bool(v)
    except (TypeError, ValueError):
        return True            # pd.NA and the like: unknown, read as held (seen)


def prior_called(prior_df, prior_allocs, *, allocs_ok: bool = True) -> "dict | None":
    """The prior trading day's enter_now names split into CALLED ("seen": `tickers`) and NOT CALLED.

    `prior_df`: the prior day's `recommendations` frame (None when its read failed). `prior_allocs`: that
    day's `db.load_budget_allocations_or_none` map ({TICKER: {"source", "released_at", ...}}), None when the
    read failed (or `allocs_ok` False; a non-dict reads as failed).

    Returns None when `prior_df` is None, a non-frame, or a NON-empty frame lacking `rec_type` or `ticker`
    (an unusable read: the caller suppresses every entry, as at HEAD, where that frame raised KeyError).
    An EMPTY frame (even a column-less one) is a clean "nothing seen". Otherwise
      {"tickers": set,                 # seen: never new today
       "not_called": [{"ticker", "lane_call"[, "why"]}...],  # sorted; captured yesterday, not called: new today
                                        # ("why": "no size" on a `buy` tag with no allocation; no key otherwise)
       "unknown": [{"ticker", "value"}...],         # unknown tag values, read as seen
       "degraded": bool}               # the allocations read failed: every enter_now name read as seen

    A row is SEEN when `already_held` is truthy; or both `email_call` and `lane_call` are blank (legacy);
    or `email_call` is in the seen class (`still_ready` is seen with no allocation: the cron never sizes a
    Still Ready name; a `buy` tag only when `prior_allocs` holds the ticker under ANY
    source, released or not: the capture tags a name `buy` before the daily budget runs, so a name the email
    showed without a size, from a leverage hold, a used-up day budget, an unreadable budget or a failed
    sizing, was not called a buy. `scanner_go`, `held`, `protective` and `sold_today` are seen without an
    allocation); or `email_call` is an unknown value (conservative). It is NOT CALLED when `email_call` is
    in the not-called class, when `email_call` is `buy` and the name has no allocation (listed with
    `"why": "no size"`; an empty readable map therefore makes every `buy` row not called), or when
    `email_call` is blank and `lane_call` is a page value (a page-only row: the cron never saw the name
    that day); a blank `email_call` with any other `lane_call` reads seen (unknown).

    Guard (the hard invariant): every ticker in `prior_allocs` whose source is the Watchlist lane's or None
    (released or not) is SEEN, whatever its tag says, so a name the morning email SIZED yesterday is never
    new today. Other sources (scan:morning, intraday) are not unioned.

    `prior_allocs` None with a readable `prior_df` degrades to the old rule (every enter_now name seen)
    and reports it; it never suppresses entries."""
    if prior_df is None:
        return None
    seen: set = set()
    not_called: dict = {}
    unknown: list = []
    every: set = set()
    no_size: set = set()
    degraded = (not isinstance(prior_allocs, dict)) or (not allocs_ok)
    alloc_names = ({_norm_tk(k) for k in prior_allocs} - {""}) if not degraded else set()
    try:
        empty = bool(prior_df.empty)
        cols = prior_df.columns
        usable = (not empty and "rec_type" in cols and "ticker" in cols)
    except AttributeError:
        return None                 # not a frame at all: the read failed
    if not empty and not usable:
        return None                 # a NON-empty frame without rec_type / ticker: the read failed
    if usable:
        rows = prior_df[prior_df["rec_type"] == "enter_now"].to_dict("records")
        for r in rows:
            tk = _norm_tk(r.get("ticker"))
            if not tk:
                continue
            every.add(tk)
            ec = normalize_tag(r.get("email_call"))
            lc = normalize_tag(r.get("lane_call"))
            if _truthy_held(r.get("already_held")):
                seen.add(tk)
            elif ec is None and lc is None:
                seen.add(tk)                                   # legacy
            elif ec is not None:
                cls = db_class(ec)
                if cls == DB_NOT_CALLED:
                    not_called.setdefault(tk, ec)
                elif cls == DB_SEEN and ec == BUY and tk not in alloc_names:
                    not_called.setdefault(tk, ec)              # shown without a size: not called a buy
                    no_size.add(tk)
                elif cls == DB_SEEN:
                    seen.add(tk)
                else:                                          # unknown (or a page value in email_call)
                    seen.add(tk)
                    unknown.append({"ticker": tk, "value": ec})
            elif lc in PAGE_VALUES:
                not_called.setdefault(tk, lc)                  # page-only row
            else:
                seen.add(tk)
                unknown.append({"ticker": tk, "value": lc})
    if degraded:
        return {"tickers": set(every), "not_called": [], "unknown": [], "degraded": True}
    if isinstance(prior_allocs, dict):
        for k, a in prior_allocs.items():
            src = a.get("source") if isinstance(a, dict) else None
            src = str(src).strip() if src is not None else ""
            if src in ("", watchlist_lane.WATCHLIST_SOURCE) and _norm_tk(k):
                seen.add(_norm_tk(k))
    return {"tickers": seen,
            "not_called": [{"ticker": t, "lane_call": v, **({"why": "no size"} if t in no_size and v == BUY
                                                               else {})}
                           for t, v in sorted(not_called.items()) if t not in seen],
            "unknown": sorted(unknown, key=lambda u: u["ticker"]),
            "degraded": False}

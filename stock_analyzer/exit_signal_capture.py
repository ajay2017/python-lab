"""Pure helpers for what the exit_signals writers record (R6 C1, ExitSignalsCachedPrice).

A deterioration signal computed from a SAVED price copy (the live read failed and the
bundle carries `stale_as_of`) is still recorded: the live protective surfaces read these
rows (the 09:45 email's exit block, its fingerprint, the Trade Journal's "matches an
active TRIM signal" caption), and `exit_velocity` (the premarket velocity alert) reads only
`composite_score`, so dropping the row would hide a computed exit.

What must not be recorded is the saved copy's price-derived figures as if they were the
day's own reading. `protective_track_record` anchors a signal on the earliest PRICED row
for a (ticker, signal_type), so a stale `price_at_signal` would become the anchor of its
measured outcome. `scrub_for_saved_copy` therefore nulls the five price-derived columns and
keeps everything else (`signal_type`, `composite_score`, ticker, date). The save's
coalesce (`db.save_exit_signals_batch`) then fills a NULL from any live same-day row, and
a later live row can still supply the price.

No DDL: the columns already exist and are nullable.

R6 C2 (ExitSignalFlicker step 1): the `exit_tier_sightings` capture. One row per held
ticker per Brief / cron build, so a tier going away is an explicit row
(`assessed=True, tier NULL`) and a name the check could not read is `assessed=False`,
never read as "cleared". `sighting_inputs` (decided where the deterioration list is
built) -> `sighting_rows` (the table's columns, stamped from the build clock) ->
`sighting_signature` (the app's write throttle) / `app_save_plan` (the app's write
decision). Everything here is pure: no clock, streamlit or db; the build clock is always
the `built_at` the caller passes (the Brief's own, never a render clock). The table has
no version column: the deterioration tier rule is held fixed for the whole capture window
(docs/plans/r6-history-rows.md, capture-window rule).
"""
from __future__ import annotations

import math
from datetime import datetime

from stock_analyzer import exit_advisor, session_phase
from stock_analyzer.market_time import ET

# The columns derived from the price series. Everything else on the row (ticker,
# signal_date, signal_type, composite_score) is kept.
PRICE_DERIVED_FIELDS: tuple = (
    "price_at_signal", "dd_from_peak_pct", "pnl_pct", "below_ma_count", "rel_strength",
)


def scrub_for_saved_copy(row: dict, price_cached: bool) -> dict:
    """Return a copy of an exit_signals row; when `price_cached`, the five price-derived
    columns are None. Never mutates `row`. A non-cached row comes back unchanged (as a
    copy)."""
    out = dict(row)
    if price_cached:
        for field in PRICE_DERIVED_FIELDS:
            out[field] = None
    return out


# ── R6 C2: exit_tier_sightings ──────────────────────────────────────────────

# The DDL's CHECK (exit_tier_sightings_source_chk): who wrote the row.
SIGHTING_SOURCES: tuple = ("app", "cron_premarket", "cron_scan")
_TIERS: tuple = (exit_advisor.WATCH, exit_advisor.TRIM, exit_advisor.EXIT)
_BASES: tuple = ("full", "depth_only")


def _tk(v) -> str:
    return str(v if v is not None else "").strip().upper()


def _finite(v):
    """`v` as a finite float, else None (NaN, inf, a non-number)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _aware(v) -> bool:
    return isinstance(v, datetime) and v.tzinfo is not None and v.tzinfo.utcoffset(v) is not None


def _ticker_set(v) -> set:
    try:
        return {_tk(t) for t in (v or ()) if _tk(t)}
    except TypeError:
        return set()


def unranked_tickers(assess_result, armed) -> "frozenset | None":
    """The held names NOT RANKED for today's de-risk trim: the tickers behind the Brief's
    "not ranked for today's de-risk trim" caption (`young_coverage.risk_off_unranked_text`:
    `assess_result["beta_unmeasured"]`, only while the check is `armed`). Empty when not
    armed or nobody is unmeasured; None when armed but the coverage read failed
    (`assess_result` unreadable), because then which names were skipped is unknown. Pure."""
    if not armed:
        return frozenset()
    try:
        items = assess_result.get("beta_unmeasured") if isinstance(assess_result, dict) else None
        if not isinstance(items, list):
            return None
        return frozenset(_tk(i.get("ticker")) for i in items
                         if isinstance(i, dict) and _tk(i.get("ticker")))
    except Exception:   # noqa: BLE001 - unreadable = unknown
        return None


def sighting_inputs(port_df, held_data, deterioration, *, split_flagged, risk_off_tickers,
                    risk_off_checked, basis, built_at, risk_off_unranked=()) -> "dict | None":
    """What one build saw of every held name: `{"built_at": built_at, "names": [...]}`, or
    None when `built_at` is not an aware datetime or `port_df` is None / empty.

    Per `port_df` ticker (upper / stripped, first row wins):
      assessed          not split-flagged AND `exit_advisor.assessable(bundle df, price)`:
                        False means the check withheld or could not read the name (absence
                        of a tier is then NOT "cleared");
      tier              the name's deterioration payload tier (WATCH / TRIM / EXIT), else
                        None; always None when not assessed;
      risk_off          True = the name carries a kept risk-off trim; False = the de-risk
                        check ran and did not name it (also when nothing was armed); None =
                        the de-risk check could not run (`risk_off_checked` False), so
                        "not named" would be a claim about a check that never happened; also
                        None for a name in `risk_off_unranked` (armed day, beta unmeasured:
                        it was never ranked for the trim, see `unranked_tickers`);
      price             the `port_df` price when finite, else None;
      price_cached      the bundle was a saved copy (`stale_as_of is not None`, the same
                        test as the app's `_es_cached` and the engine's snapshot loops);
      dd_from_peak_pct  from the payload, None when the name has none;
      basis             "full" / "depth_only" (the build's `deterioration_basis`), else None.
    Never raises on a malformed container; the caller decides what a None result means."""
    if not _aware(built_at) or port_df is None or getattr(port_df, "empty", True):
        return None
    flagged = _ticker_set(split_flagged)
    risk_off = _ticker_set(risk_off_tickers)
    unranked = _ticker_set(risk_off_unranked)
    payloads: dict = {}
    for p in (deterioration if isinstance(deterioration, (list, tuple)) else ()):
        if isinstance(p, dict) and _tk(p.get("ticker")) and _tk(p.get("ticker")) not in payloads:
            payloads[_tk(p.get("ticker"))] = p
    held = held_data if isinstance(held_data, dict) else {}
    basis_out = basis if basis in _BASES else None
    names: list = []
    seen: set = set()
    for _, row in port_df.iterrows():
        t = _tk(row.get("Ticker"))
        if not t or t in seen:
            continue
        seen.add(t)
        price = _finite(row.get("Price"))
        bundle = held.get(t)
        bundle = bundle if isinstance(bundle, dict) else {}
        try:
            can_read = exit_advisor.assessable(bundle.get("df"), price)
        except Exception:   # noqa: BLE001 - a malformed frame is "could not read", never a raise
            can_read = False
        assessed = t not in flagged and can_read
        payload = payloads.get(t) if assessed else None
        tier = payload.get("tier") if payload is not None else None
        names.append({
            "ticker": t,
            "assessed": assessed,
            "tier": tier if tier in _TIERS else None,
            "risk_off": ((t in risk_off) if t not in unranked else None)
                        if risk_off_checked else None,
            "price": price,
            "price_cached": bundle.get("stale_as_of") is not None,
            "dd_from_peak_pct": _finite(payload.get("dd_from_peak_pct")) if payload else None,
            "basis": basis_out,
        })
    return {"built_at": built_at, "names": names}


def sighting_rows(inputs, *, source) -> list:
    """The `exit_tier_sightings` rows for one build (columns exactly the DDL's, no id):
    `seen_at` = the build's `built_at`, `session_date` its ET date, `phase` /
    `price_session` from `session_phase.phase(built_at)` (a pre-open build's prices belong
    to the last completed session).

    [] when `inputs` is None / malformed, when `source` is not one of `SIGHTING_SOURCES`,
    or when the phase is a closed day or unknown (a weekend or holiday build describes no
    session). Pure: the clock is the inputs' own `built_at`."""
    if source not in SIGHTING_SOURCES or not isinstance(inputs, dict):
        return []
    built_at, names = inputs.get("built_at"), inputs.get("names")
    if not _aware(built_at) or not isinstance(names, list):
        return []
    ph = session_phase.phase(built_at)
    if ph["phase"] not in (session_phase.PRE_OPEN, session_phase.OPEN, session_phase.AFTER_CLOSE):
        return []
    session_date = built_at.astimezone(ET).date()
    rows = []
    for n in names:
        if not isinstance(n, dict) or not _tk(n.get("ticker")):
            continue
        rows.append({
            "seen_at": built_at,
            "session_date": session_date,
            "phase": ph["phase"],
            "price_session": ph["session"],
            "source": source,
            "ticker": _tk(n.get("ticker")),
            "assessed": bool(n.get("assessed")),
            "tier": n.get("tier") if n.get("tier") in _TIERS else None,
            "risk_off": n.get("risk_off") if isinstance(n.get("risk_off"), bool) else None,
            "price": _finite(n.get("price")),
            "price_cached": n.get("price_cached") if isinstance(n.get("price_cached"), bool) else None,
            "dd_from_peak_pct": _finite(n.get("dd_from_peak_pct")),
            "basis": n.get("basis") if n.get("basis") in _BASES else None,
        })
    return rows


def sighting_signature(rows) -> tuple:
    """What changed between two builds, for the app's write throttle: the sorted tuple of
    `(ticker, tier, risk_off, assessed)` (`risk_off` True / False / None, see
    `sighting_inputs`). Price and the build clock are not part of it."""
    return tuple(sorted(
        ((str(r.get("ticker")), r.get("tier"),
          r.get("risk_off") if isinstance(r.get("risk_off"), bool) else None,
          bool(r.get("assessed")))
         for r in (rows or ()) if isinstance(r, dict)),
        key=lambda s: (s[0], s[1] or "", -1 if s[2] is None else int(s[2]), s[3])))


def app_save_plan(brief, last_sigs, *, readonly, offline) -> "dict | None":
    """The app's sightings write decision for one Brief build: None (do not write) or
    `{"rows", "key", "signature", "last_sigs"}`.

    No write when the viewer is read-only, the Brief is offline, the Brief carries no
    `exit_sighting_inputs` (a Brief memoised before the key, or a failed deterioration
    check, which the engine publishes as None, never as all-NULL tiers), the rows are empty
    (a closed day), or `sighting_signature(rows)` equals the one stored for this
    `(session_date, "app")`. The first build of a session and every change of the tier map
    write (A -> B -> A writes three times). The caller stores `plan["last_sigs"]` ONLY
    after a True save, so a failed save is retried on the next build. `last_sigs` keeps just
    the current key, so a new ET date resets the throttle. Never raises."""
    if readonly or offline or not isinstance(brief, dict):
        return None
    rows = sighting_rows(brief.get("exit_sighting_inputs"), source="app")
    if not rows:
        return None
    key = (rows[0]["session_date"], "app")
    sig = sighting_signature(rows)
    stored = last_sigs.get(key) if isinstance(last_sigs, dict) else None
    if stored is not None and stored == sig:
        return None
    return {"rows": rows, "key": key, "signature": sig, "last_sigs": {key: sig}}


# ── B2 C1: the WATCH payloads the capture records ───────────────────────────

def _watch_row(ticker, src) -> dict:
    """One WATCH payload: the ticker plus the five figures the `exit_signals` row records."""
    return {
        "ticker": ticker,
        "price": src.get("price"),
        "dd_from_peak_pct": src.get("dd_from_peak_pct"),
        "pnl_pct": src.get("pnl_pct"),
        "below_ma_count": src.get("below_ma_count"),
        "rel_strength": src.get("rel_strength"),
    }


def covered_trim_payloads(brief) -> "list | None":
    """The deterioration tier payloads of names whose fixed-percent trim is covered or held
    (`Brief["fixed_trim_tier_rows"]`, FixedPctTrimRepeatsAfterLog C2 option (c): the tier is the
    record, so a name with no TRIM card still gets its `exit_signals` row). The same six keys as
    `watch_payloads`, ticker upper-cased, first wins per ticker, non-dict items skipped.
    None = the key is missing or None (couldn't check); [] = checked, none. Never raises."""
    try:
        if not isinstance(brief, dict):
            return None
        rows = brief.get("fixed_trim_tier_rows")
        if not isinstance(rows, list):
            return None
        out: list = []
        seen: set = set()
        for r in rows:
            if not isinstance(r, dict):
                continue
            key = _tk(r.get("ticker"))
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(_watch_row(key, r))
        return out
    except Exception:  # noqa: BLE001
        return None


def watch_payloads(brief) -> list:
    """The deterioration WATCH payloads in a Brief, one per ticker, for the app's two WATCH
    capture loops (the `exit_signals` WATCH row and the judgment opinion).

    Two places hold one: a Review `DETERIORATION_WATCH` item (the usual place) and, since B2 C1
    (CriticalNewsHidesDetWatch), the `det_watch` dict on an Act critical-news card, because that
    card hides the name's Review Watch (one card per name) but the Watch's state is still a
    signal to record. A news card that folded into a risk-off trim has lost `det_watch` (it is a
    news-only key), so it yields nothing here, as the Review Watch it replaced never did.

    Returns `[{"ticker", "price", "dd_from_peak_pct", "pnl_pct", "below_ma_count",
    "rel_strength"}]`, first source wins per upper-cased ticker, Review items first (the
    pre-B2 order). A malformed Brief or item is skipped; never raises."""
    out: list = []
    seen: set = set()

    def _add(ticker, src):
        key = _tk(ticker)
        if not key or key in seen or not isinstance(src, dict):
            return
        seen.add(key)
        out.append(_watch_row(ticker, src))

    review = brief.get("review_list") if isinstance(brief, dict) else None
    for it in (review if isinstance(review, list) else ()):
        if not isinstance(it, dict):
            continue
        action = it.get("action")
        if isinstance(action, dict) and action.get("type") == "DETERIORATION_WATCH":
            _add(it.get("ticker"), it)
    act = brief.get("act_today") if isinstance(brief, dict) else None
    for it in (act if isinstance(act, list) else ()):
        if isinstance(it, dict) and it.get("kind") == "critical_news":
            _add(it.get("ticker"), it.get("det_watch"))
    return out

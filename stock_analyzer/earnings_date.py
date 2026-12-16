"""Gate module: the ONE resolved next-earnings date (buy-check C3a,
docs/plans/entry-fail-closed-c3-spec.md, with the owner's 2026-11-27 amendments).

Yahoo serves a past earnings date for weeks after a report (NVDA 11-17 and TGT 11-18
were still on file on 11-27), so a date on file may be a past report rather than the
next one. Every reader used to take whatever the bundle's `earnings` said, so a
past date read as "no risk ahead". `resolve` is called ONCE, in the producer
(`bundle_loader.load_bundle`), from Yahoo's dates plus the FMP calendar cross-check
(`earnings_xcheck`), and every reader sees the same answer.

States of `resolve(...)["state"]`:
  not_applicable        a fund (earnings don't apply).
  date                  a confirmed-or-plausible NEXT date (today or later): the EARLIEST
                        of Yahoo's and FMP's future dates (a wrong early date costs a few
                        extra held days, never a missed report).
  reported              FMP shows a report WITH an actual EPS in the last
                        EARNINGS_REPORTED_CLEAR_DAYS days and no future date: it just
                        reported; the next date isn't on any calendar yet. Passes.
  reported_unconfirmed  Yahoo's date is older than EARNINGS_PAST_DATE_HOLD_DAYS and no
                        future date exists anywhere: it reported long ago and the next date
                        isn't announced. Passes (`date` is None; `last_reported` is the
                        Yahoo date).
  no_date               Yahoo answered and nothing is announced (a fresh listing). Passes.
  failed                a read that didn't confirm the date: reason `read_failed`,
                        `past_unconfirmed` (Yahoo's date is within the hold window and
                        FMP shows nothing), `past_unchecked` (same, but the FMP calendar
                        couldn't be read) or `stale_copy` (a saved last-good copy).

FMP's free plan covers only a fixed sample of about 70 large names, so for any other
symbol "no FMP row" is not evidence of anything; the 14-day hold is what protects those.

A PARTIAL cross-check (the FMP past-window call failed, the future one answered; see
`earnings_xcheck`) feeds FMP's upcoming dates into the `date` rule but never `reported`:
the past half was never read, so a recent Yahoo past date reads `past_unchecked`.

Every result also carries `when`: "bmo" (before the open) / "amc" (after the close) / ""
(unknown). It is set only on a `date` result whose chosen date is the FMP date that
carries a timing (source "fmp" or "both"); a Yahoo-only or Yahoo-earlier date, every
other state and a legacy stamp without the key read "" (`timing_for`; report-day
earnings #25, docs/plans/report-day-earnings.md).

`date` is the resolved NEXT date as an ISO string (None for every other state), never in
the past. `display` and `held_unconfirmed_line` turn a resolved dict into text. Pure: no
clock (today is passed in), no streamlit, no db, nothing raises, inputs are never mutated.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from stock_analyzer import asset_type
from stock_analyzer.constants import (
    EARNINGS_IMMINENT_DAYS, EARNINGS_PAST_DATE_HOLD_DAYS, EARNINGS_REPORTED_CLEAR_DAYS,
    EARNINGS_URGENCY_SOON_DAYS, EARNINGS_XCHECK_HORIZON_DAYS,
)

STATE_NOT_APPLICABLE = "not_applicable"
STATE_DATE = "date"
STATE_REPORTED = "reported"
STATE_REPORTED_UNCONFIRMED = "reported_unconfirmed"
STATE_NO_DATE = "no_date"
STATE_FAILED = "failed"

REASON_READ_FAILED = "read_failed"
REASON_PAST_UNCONFIRMED = "past_unconfirmed"
REASON_PAST_UNCHECKED = "past_unchecked"
REASON_STALE_COPY = "stale_copy"

# The cross-check stand-in for "no usable index" (a failed / missing index).
_XC_FAILED = {"state": "failed", "upcoming": [], "reported": None, "when": {}}

_TIMINGS = ("bmo", "amc")   # the only report times kept (before the open / after the close)


def _parse_iso(raw) -> "date | None":
    """A date for 'YYYY-MM-DD...' (a timestamp keeps its first 10 characters), else
    None. Never raises."""
    try:
        s = str(raw)[:10]
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _short(d: date) -> str:
    """'Mon Nov 23' (no zero-padded day)."""
    return f"{d:%a %b} {d.day}"


def _result(state, *, date_=None, source=None, reason=None, yahoo_date=None,
            last_reported=None, disagree=None, when="") -> dict:
    # `when` is "bmo" / "amc" / "" (report-day earnings #25): set only on a `date` result
    # whose chosen date is the FMP date that carries a timing; a legacy stamp has no key.
    return {"state": state, "date": date_, "source": source, "reason": reason,
            "yahoo_date": yahoo_date, "last_reported": last_reported,
            "disagree": disagree, "when": when}


def yahoo_dates(raw) -> "list[str]":
    """Sorted unique ISO dates from Yahoo's raw earnings value: a list / tuple / set of
    date-likes, a single string / date, or None. Items that don't parse are dropped.
    Never raises."""
    try:
        if raw is None:
            return []
        if isinstance(raw, (str, bytes, date)):
            items = [raw]
        elif isinstance(raw, (list, tuple, set, frozenset)):
            items = list(raw)
        else:
            return []
        out = set()
        for it in items:
            d = _parse_iso(it)
            if d is not None:
                out.add(d.isoformat())
        return sorted(out)
    except Exception:
        return []


def _clean_when(raw) -> dict:
    """{iso: "bmo" | "amc"} from an index row's `when` map: only entries whose key parses
    as an ISO date and whose value is "bmo" / "amc". {} for anything else. Never raises."""
    try:
        if not isinstance(raw, dict):
            return {}
        out = {}
        for k, v in raw.items():
            d = _parse_iso(k)
            if d is not None and v in _TIMINGS:
                out[d.isoformat()] = v
        return out
    except Exception:
        return {}


def xcheck_for(index, ticker) -> dict:
    """The FMP cross-check slice for one ticker: {"state": "ok" | "partial" | "failed",
    "upcoming": [iso], "reported": iso | None, "when": {iso: "bmo" | "amc"}}. `when` keeps
    only entries whose key is an ISO date and whose value is "bmo" / "amc" ({} when none,
    and for a failed state). A missing / failed index reads failed
    (never an empty "ok"); an ok index with no row for the ticker reads ok with nothing.
    A partial index (the past call failed, the future one answered) gives the same lookup
    with state "partial" and `reported` ALWAYS None, even if a row carries one: the past
    half was never read. Looks the symbol up upper-cased, then with '.' and '-' swapped
    (BRK-B / BRK.B). Never raises."""
    try:
        st_ = index.get("state") if isinstance(index, dict) else None
        if st_ not in ("ok", "partial"):
            return dict(_XC_FAILED, upcoming=[], when={})
        by = index.get("by_ticker")
        if not isinstance(by, dict):
            return dict(_XC_FAILED, upcoming=[], when={})
        t = str(ticker or "").strip().upper()
        row = by.get(t)
        if row is None and t:
            for alt in (t.replace(".", "-"), t.replace("-", ".")):
                if alt != t and by.get(alt) is not None:
                    row = by.get(alt)
                    break
        if not isinstance(row, dict):
            return {"state": st_, "upcoming": [], "reported": None, "when": {}}
        return {"state": st_,
                "upcoming": yahoo_dates(row.get("upcoming")),
                "reported": (None if st_ == "partial" else
                             (_parse_iso(row.get("reported")).isoformat()
                              if _parse_iso(row.get("reported")) else None)),
                "when": _clean_when(row.get("when"))}
    except Exception:
        return dict(_XC_FAILED, upcoming=[], when={})


def resolve(*, is_fund, stale_copy, yahoo_dates, yahoo_status, xcheck, today) -> dict:
    """Resolve the next earnings date (see the module docstring for the states).

    Rules, in order: (1) a fund -> not_applicable; (2) a stale saved copy -> failed
    (stale_copy); (3) Yahoo dates >= today and FMP upcoming dates in [today, today +
    EARNINGS_XCHECK_HORIZON_DAYS] (FMP only when its cross-check read ok or partial):
    either present -> `date` = the earliest; (4) FMP ok (never partial: its past half
    wasn't read) + a report with an actual EPS in [today - EARNINGS_REPORTED_CLEAR_DAYS,
    today - 1] -> reported; (5) a Yahoo date in the past: within EARNINGS_PAST_DATE_HOLD_DAYS
    -> failed (past_unconfirmed when the cross-check read ok, else past_unchecked, which a
    partial one is), older -> reported_unconfirmed; (6) Yahoo status "no_date" -> no_date;
    (7) anything else -> failed (read_failed).

    `today` is an ET date (the caller's `today_et()`); `yahoo_dates` is the output of the
    module's `yahoo_dates()` (a list of ISO strings); `xcheck` the output of `xcheck_for`.
    Never raises: any bad input reads failed / read_failed."""
    try:
        if is_fund:
            return _result(STATE_NOT_APPLICABLE)
        ydates = sorted({d for d in (_parse_iso(x) for x in (yahoo_dates or []))
                         if d is not None})
        if stale_copy:
            return _result(STATE_FAILED, reason=REASON_STALE_COPY)
        if not isinstance(today, date) or isinstance(today, datetime):
            return _result(STATE_FAILED, reason=REASON_READ_FAILED)
        xc = xcheck if isinstance(xcheck, dict) else _XC_FAILED
        fut_ok = xc.get("state") in ("ok", "partial")   # rule 3: FMP upcoming dates usable
        past_ok = xc.get("state") == "ok"               # rule 4 `reported`, rule 5's reason
        horizon = today + timedelta(days=EARNINGS_XCHECK_HORIZON_DAYS)

        y_future = [d for d in ydates if d >= today]
        f_future = []
        if fut_ok:
            up = xc.get("upcoming")
            f_future = sorted(
                d for d in (_parse_iso(x) for x in (up if isinstance(up, (list, tuple)) else []))
                if d is not None and today <= d <= horizon)
        y_past = [d for d in ydates if d < today]
        y_last_past = y_past[-1] if y_past else None

        # 3. a future date from either source: the EARLIEST wins.
        if y_future or f_future:
            y_first = y_future[0] if y_future else None
            f_first = f_future[0] if f_future else None
            chosen = min(d for d in (y_first, f_first) if d is not None)
            if y_first is not None and f_first is not None:
                source = "both" if y_first == f_first else (
                    "yahoo" if chosen == y_first else "fmp")
                disagree = ({"yahoo": y_first.isoformat(), "fmp": f_first.isoformat()}
                            if y_first != f_first else None)
            else:
                source = "yahoo" if y_first is not None else "fmp"
                disagree = None
            # Report timing (#25): only the FMP date carries one, so it is kept only when
            # the chosen date IS that FMP date (source "fmp" or "both"); a Yahoo-only or
            # Yahoo-earlier date reads unknown ("").
            when = ""
            if fut_ok and f_first is not None and chosen == f_first:
                when = _clean_when(xc.get("when")).get(chosen.isoformat(), "")
            return _result(STATE_DATE, date_=chosen.isoformat(), source=source,
                           yahoo_date=(y_first or y_last_past).isoformat()
                           if (y_first or y_last_past) else None,
                           disagree=disagree, when=when)

        # 4. FMP shows a report with an actual EPS recently, no future date anywhere.
        if past_ok:
            rep = _parse_iso(xc.get("reported"))
            if rep is not None and (today - timedelta(days=EARNINGS_REPORTED_CLEAR_DAYS)
                                    <= rep <= today - timedelta(days=1)):
                return _result(STATE_REPORTED, source="fmp",
                               yahoo_date=y_last_past.isoformat() if y_last_past else None,
                               last_reported=rep.isoformat())

        # 5. Yahoo still shows a past date and nothing confirms a next one.
        if y_last_past is not None:
            if y_last_past >= today - timedelta(days=EARNINGS_PAST_DATE_HOLD_DAYS):
                return _result(
                    STATE_FAILED,
                    reason=REASON_PAST_UNCONFIRMED if past_ok else REASON_PAST_UNCHECKED,
                    yahoo_date=y_last_past.isoformat())
            return _result(STATE_REPORTED_UNCONFIRMED, source="yahoo",
                           yahoo_date=y_last_past.isoformat(),
                           last_reported=y_last_past.isoformat())

        # 6. Yahoo answered and announced nothing.
        if yahoo_status == STATE_NO_DATE:
            return _result(STATE_NO_DATE)

        # 7. couldn't tell.
        return _result(STATE_FAILED, reason=REASON_READ_FAILED)
    except Exception:
        return _result(STATE_FAILED, reason=REASON_READ_FAILED)


def timing_for(bundle, iso) -> str:
    """The report timing ("bmo" before the open / "amc" after the close) the bundle's
    resolved stamp carries for the date `iso` (a `date` or an ISO string), else "" (unknown).
    "" unless the stamp is a `date` state whose date equals `iso` and whose `when` is
    "bmo" / "amc"; a legacy stamp without the key, a non-dict bundle and every other
    state read "". Never raises."""
    try:
        res = raw_resolved(bundle)
        if res is None or res.get("state") != STATE_DATE:
            return ""
        want = _parse_iso(iso)
        have = _parse_iso(res.get("date"))
        if want is None or have is None or want != have:
            return ""
        w = res.get("when")
        return w if w in _TIMINGS else ""
    except Exception:
        return ""


def _days_between(iso, today) -> "int | None":
    d = _parse_iso(iso)
    if d is None or not isinstance(today, date):
        return None
    t = today.date() if isinstance(today, datetime) else today
    return (d - t).days


def display(resolved, today) -> dict:
    """{"date_text", "days", "urgency", "note"} for one resolved dict.

    urgency: imminent (0 to EARNINGS_IMMINENT_DAYS days), soon (to
    EARNINGS_URGENCY_SOON_DAYS), ahead (beyond), reported (reported / reported_unconfirmed),
    unconfirmed (failed, or a `date` that has passed since the data loaded), none
    (no_date, or nothing resolved), n/a (a fund). `date_text` is the ISO date when there
    is a next date, else "-"; `days` is whole days to the next date (None otherwise);
    `note` is a plain-text line for the reported / unconfirmed / no-date cases.
    Never raises; no `$` and no `**` in any text."""
    blank = {"date_text": "—", "days": None, "urgency": "none", "note": None}
    try:
        if not isinstance(resolved, dict):
            return dict(blank)
        state = resolved.get("state")
        if state == STATE_NOT_APPLICABLE:
            return {"date_text": "n/a", "days": None, "urgency": "n/a", "note": None}
        if state == STATE_DATE:
            days = _days_between(resolved.get("date"), today)
            d = _parse_iso(resolved.get("date"))
            if days is None or d is None:
                return {"date_text": "—", "days": None, "urgency": "unconfirmed",
                        "note": "the earnings date couldn't be placed on the calendar"}
            if days < 0:
                return {"date_text": d.isoformat(), "days": days, "urgency": "unconfirmed",
                        "note": f"the earnings date on file ({_short(d)}) has passed since "
                                "the data loaded"}
            urgency = ("imminent" if days <= EARNINGS_IMMINENT_DAYS
                       else "soon" if days <= EARNINGS_URGENCY_SOON_DAYS else "ahead")
            note = None
            dis = resolved.get("disagree")
            if isinstance(dis, dict):
                y, f = _parse_iso(dis.get("yahoo")), _parse_iso(dis.get("fmp"))
                if y is not None and f is not None:
                    note = (f"Yahoo shows {_short(y)}, the FMP calendar {_short(f)}; "
                            "the earlier date is used.")
            return {"date_text": d.isoformat(), "days": days, "urgency": urgency,
                    "note": note}
        if state in (STATE_REPORTED, STATE_REPORTED_UNCONFIRMED):
            rep = _parse_iso(resolved.get("last_reported"))
            when = f"reported on {_short(rep)}" if rep is not None else "reported recently"
            tail = ("the next date isn't on the calendar yet" if state == STATE_REPORTED
                    else "the next date isn't announced yet")
            return {"date_text": "—", "days": None, "urgency": "reported",
                    "note": f"{when}; {tail}"}
        if state == STATE_NO_DATE:
            return {"date_text": "—", "days": None, "urgency": "none",
                    "note": "no earnings date announced yet"}
        if state == STATE_FAILED:
            reason = resolved.get("reason")
            y = _parse_iso(resolved.get("yahoo_date"))
            if reason == REASON_PAST_UNCONFIRMED and y is not None:
                note = (f"the earnings date on file ({_short(y)}) has passed and the next "
                        "one couldn't be confirmed")
            elif reason == REASON_PAST_UNCHECKED and y is not None:
                note = (f"the earnings date on file ({_short(y)}) has passed and the "
                        "earnings calendar couldn't be read to confirm the next one")
            elif reason == REASON_STALE_COPY:
                note = "a saved copy of the data can't show the earnings date"
            else:
                note = "the next earnings date couldn't be read"
            return {"date_text": "—", "days": None, "urgency": "unconfirmed",
                    "note": note}
        return dict(blank)
    except Exception:
        return dict(blank)


def held_unconfirmed_line(ticker, resolved, weight, floor_pct) -> "str | None":
    """The one-line Review caption for a HELD name whose earnings date is unconfirmed
    (spec Q6; wired in C3b): None unless `resolved` is a failed read and `weight` /
    `floor_pct` are finite numbers and `weight` is above `floor_pct` (the text says so).
    `floor_pct` is the earnings-week line the caller's rule uses (never chosen here). Plain text: no `$`, no `**`. Never raises."""
    try:
        if not isinstance(resolved, dict) or resolved.get("state") != STATE_FAILED:
            return None
        w, fl = float(weight), float(floor_pct)
        if not (math.isfinite(w) and math.isfinite(fl)) or isinstance(weight, bool):
            return None
        # The line says the weight is ABOVE the earnings-week line: say nothing when it
        # isn't (buy-check C3b; the C3a reviewer's note).
        if not w > fl:
            return None
        t = str(ticker or "").strip().upper()
        if not t:
            return None
        y = _parse_iso(resolved.get("yahoo_date"))
        reason = resolved.get("reason")
        if reason in (REASON_PAST_UNCONFIRMED, REASON_PAST_UNCHECKED) and y is not None:
            why = (f"the date on file ({_short(y)}) has passed and no next date could be "
                   "confirmed")
        elif reason == REASON_STALE_COPY:
            why = "a saved copy of the data can't show the date"
        else:
            why = "the next date couldn't be read"
        return (f"Earnings date unconfirmed for {t}: {why}. If it reports this week, its "
                f"{w:.1f}% is above your {fl:.1f}% earnings-week line; confirm the date "
                "on the company's investor-relations page.")
    except Exception:
        return None


# ── Display helpers (buy-check C3c) ─────────────────────────────────────────────
# Every page that shows a held or candidate name's earnings date reads it through
# these, so a date that has passed or a read that failed never prints as an
# upcoming date. No new threshold: the windows come from `display`.
_DATE_URGENCIES = ("imminent", "soon", "ahead")


def raw_resolved(bundle) -> "dict | None":
    """The bundle's `earnings_resolved` stamp (a dict), else None (a legacy / test
    bundle, or not a dict). Never raises."""
    try:
        er = bundle.get("earnings_resolved") if isinstance(bundle, dict) else None
        return er if isinstance(er, dict) else None
    except Exception:
        return None


def _unstamped(bundle) -> "dict | None":
    """A stand-in resolved dict for a bundle with no stamp: its `earnings` as a plain
    next date, else None."""
    try:
        if not isinstance(bundle, dict) or not bundle.get("earnings"):
            return None
        d = _parse_iso(bundle.get("earnings"))
        return ({"state": STATE_DATE, "date": d.isoformat(), "disagree": None}
                if d is not None else None)
    except Exception:
        return None


def held_view(bundle, fallback_iso, today) -> dict:
    """{"date": date | None, "days": int | None, "urgency", "note"} for one held name
    (Catalyst Watch, Summary). A bundle with an `earnings_resolved` stamp reads through
    `display` and IGNORES `fallback_iso` (the backfill only fills a name whose bundle
    carries no stamp); an unstamped bundle's `earnings` (else `fallback_iso`) is read as
    a plain date. `date` / `days` are set only for a next date (urgency imminent / soon /
    ahead); a failed read, a report already out and a date that has passed since the
    data loaded carry None for both. Never raises."""
    blank = {"date": None, "days": None, "urgency": "none", "note": None}
    try:
        res = raw_resolved(bundle) or _unstamped(bundle)
        if res is None and fallback_iso:
            d = _parse_iso(fallback_iso)
            res = ({"state": STATE_DATE, "date": d.isoformat(), "disagree": None}
                   if d is not None else None)
        if res is None:
            return dict(blank)
        v = display(res, today)
        if v["urgency"] in _DATE_URGENCIES:
            return {"date": _parse_iso(v["date_text"]), "days": v["days"],
                    "urgency": v["urgency"], "note": v["note"]}
        return {"date": None, "days": None, "urgency": v["urgency"], "note": v["note"]}
    except Exception:
        return dict(blank)


def table_label(bundle, today) -> str:
    """The short Earnings cell for a table (📈 Analysis, the Market Scanner evidence
    table): '2026-12-01 (3d)' for a next date; 'Unconfirmed' for a failed read or a date
    that has passed; 'Reported (next not announced)'; 'n/a' for a fund; '—' otherwise.
    Plain text; never raises."""
    try:
        v = display(raw_resolved(bundle) or _unstamped(bundle), today)
        u = v["urgency"]
        if u in _DATE_URGENCIES and v["days"] is not None:
            return f"{v['date_text']} ({v['days']}d)"
        if u == "unconfirmed":
            return "Unconfirmed"
        if u == "reported":
            return "Reported (next not announced)"
        if u == "n/a":
            return "n/a"
        return "—"
    except Exception:
        return "—"


def bundle_note(bundle, today) -> "tuple[str, str] | None":
    """(kind, text) for a name whose bundle has NO next date to show, else None: kind
    'unconfirmed' (a failed read, or a date that has passed: the app couldn't tell when
    it reports) or 'info' (a report already out, or nothing announced). Used under
    📈 Analysis and the Market Scanner evidence where the date line would be blank. A
    fund, a bundle with a next date and a bundle with no stamp return None. Plain text;
    never raises."""
    try:
        res = raw_resolved(bundle)
        if res is None:
            return None
        v = display(res, today)
        u = v["urgency"]
        if u in _DATE_URGENCIES or u == "n/a" or not v["note"]:
            return None
        if u == "unconfirmed":
            return ("unconfirmed",
                    f"Next earnings date unconfirmed: {v['note']}. Check the company's "
                    "investor-relations page before acting.")
        return ("info", f"Earnings: {v['note']}.")
    except Exception:
        return None


def unconfirmed_card_line(ticker, resolved) -> "str | None":
    """A plain one-line note for a Brief card on a held name whose next earnings date
    couldn't be confirmed (None unless `resolved` is a failed read). Unlike
    `held_unconfirmed_line` it says nothing about the earnings-week line, so it fits a
    card that is not an earnings-week trim. Plain text: no `$`, no `**`. Never raises."""
    try:
        if not isinstance(resolved, dict) or resolved.get("state") != STATE_FAILED:
            return None
        t = str(ticker or "").strip().upper()
        if not t:
            return None
        y = _parse_iso(resolved.get("yahoo_date"))
        reason = resolved.get("reason")
        if reason in (REASON_PAST_UNCONFIRMED, REASON_PAST_UNCHECKED) and y is not None:
            why = f"the date on file, {_short(y)}, has passed"
        elif reason == REASON_STALE_COPY:
            why = "a saved copy of the data can't show the date"
        else:
            why = "the next date couldn't be read"
        return (f"Next earnings date unconfirmed for {t} ({why}); check the company's "
                "investor-relations page.")
    except Exception:
        return None


def card_note(ticker, held_data) -> "str | None":
    """The plain unconfirmed-date note for a Brief card on `ticker` (buy-check C3c, a):
    None unless the held bundle's read is failed. A name the C3b `earnings_unconfirmed`
    list carries gets that item's own line instead (`listed_line`). Never raises."""
    try:
        t = str(ticker or "").strip().upper()
        if not t or not isinstance(held_data, dict):
            return None
        bundle = next((v for k, v in held_data.items() if str(k).strip().upper() == t), None)
        return unconfirmed_card_line(t, raw_resolved(bundle))
    except Exception:
        return None


def listed_line(ticker, items) -> "str | None":
    """The `line` of the C3b `earnings_unconfirmed` item for `ticker` (the Brief's own
    held-name caption: the weight sentence that sits above the earnings-week line), else
    None. `items` is the Brief's list of {ticker, line, ...} dicts; anything else reads
    as no item. Never raises."""
    try:
        t = str(ticker or "").strip().upper()
        if not t or not isinstance(items, list):
            return None
        for it in items:
            if (isinstance(it, dict) and str(it.get("ticker") or "").strip().upper() == t
                    and it.get("line")):
                return str(it["line"])
        return None
    except Exception:
        return None


def uncarded_items(items, on_card) -> list:
    """The C3b `earnings_unconfirmed` items whose ticker has NOT already been shown on a
    Brief card this run (`on_card`: a set of upper-cased tickers), so the standalone
    caption never repeats a name its card already says. A name with no card keeps its
    caption. Never raises."""
    try:
        if not isinstance(items, list):
            return []
        seen = {str(x).strip().upper() for x in (on_card or ())}
        return [it for it in items
                if isinstance(it, dict)
                and str(it.get("ticker") or "").strip().upper() not in seen]
    except Exception:
        return []


def disagree_note(bundle, today) -> "str | None":
    """'Yahoo shows Thu Dec 3, the FMP calendar Tue Dec 1; the earlier date is used.' for
    a name whose two date sources disagree on a still-upcoming date, else None (buy-check
    C3c, c: shown on an earnings-week trim card). Never raises."""
    try:
        res = raw_resolved(bundle)
        if (res is None or res.get("state") != STATE_DATE
                or not isinstance(res.get("disagree"), dict)):
            return None
        v = display(res, today)
        return v["note"] if v["urgency"] in _DATE_URGENCIES else None
    except Exception:
        return None


def resolve_raw_bundles(bundles, xcheck_index, today) -> dict:
    """Copies of raw `fetch_ticker_bundle` bundles stamped the way
    `bundle_loader.load_bundle` stamps its own: `earnings_resolved` from Yahoo's dates
    plus the FMP cross-check index, `earnings` replaced by the resolved next date (None
    otherwise) and `earnings_yahoo` keeping Yahoo's raw value. For the Market Scanner's
    Signal Evidence, which reads raw bundles. An empty / non-dict bundle (a failed fetch)
    and an exception while resolving both read failed / read_failed, never a date. A fund
    is told by `info["quoteType"]`, else by bundle_loader's known-funds roster. Inputs are never mutated; never raises."""
    out: dict = {}
    try:
        items = list((bundles or {}).items())
    except Exception:
        return {}
    # The funds `load_bundle` reads as not_applicable when Yahoo's quoteType is missing
    # (the sector / factor ETFs): the SAME roster, imported lazily (bundle_loader imports
    # this module).
    try:
        from stock_analyzer.bundle_loader import _KNOWN_FUNDS as _known_funds
    except Exception:
        _known_funds = frozenset()
    for tk, b in items:
        try:
            if not isinstance(b, dict) or not b:
                # A failed fetch (an empty bundle) is an unread date, not a missing key.
                out[tk] = {"earnings": None, "earnings_yahoo": None,
                           "earnings_resolved": _result(STATE_FAILED, reason=REASON_READ_FAILED)}
                continue
            info = b["info"] if isinstance(b.get("info"), dict) else {}
            res = resolve(
                is_fund=(asset_type.from_quote_type(info.get("quoteType")) == asset_type.ASSET_TYPE_ETF
                         or (not info.get("quoteType") and str(tk).upper() in _known_funds)),
                stale_copy=False,
                yahoo_dates=yahoo_dates(b.get("earnings_dates") or b.get("earnings")),
                yahoo_status=b.get("earnings_status"),
                xcheck=xcheck_for(xcheck_index, tk), today=today)
            nb = dict(b)
            nb["earnings_yahoo"] = b.get("earnings")
            nb["earnings"] = res.get("date")
            nb["earnings_resolved"] = res
            out[tk] = nb
        except Exception:
            nb = dict(b) if isinstance(b, dict) else {}
            nb["earnings_yahoo"] = nb.get("earnings")
            nb["earnings"] = None
            nb["earnings_resolved"] = _result(STATE_FAILED, reason=REASON_READ_FAILED)
            out[tk] = nb
    return out

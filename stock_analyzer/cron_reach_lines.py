"""What the cron scan lane says about the sector-scan names it did NOT rank
(B2-lite C2, docs/plans/lane-b-design-risk-check.md section 3: B4 / B5 / B6 / B7 / C4 / B3 interim).

Register rows closed on the cron side by this module: CronScanUnreadUnnamed (the lane logged
nothing about a name Yahoo dropped), ScanDropUnnamed (the cron leg: the morning email named no
unranked name), CronNoMovers (the cron picks never see the breakout movers; the email now says
where they are decided) and CronLeadingSectorsEmpty (the cron ranks picks without the
leading-sector lift 🏠 Grow Today adds: disclose-only until the ~2027-01-15 re-run).

`stock_analyzer.scan_coverage` stays THE decider of which names weren't ranked and why:
`scan_reach` calls its `read_record` and `sector_view` (the Grow surface, so held names are left
out: their bundles are read separately) and never copies their logic. This module decides only
the outage (more than `SCAN_UNREAD_OUTAGE_FRAC` of the requested names unread, or the price
download itself failed: the scan lane goes red) and renders plain text for the log and the
morning email. A smaller partial read is logged and named in the email, never red.

Pure: no Streamlit, no database, no network, no clock. Plain text only (the email renderer
escapes it). Every public function returns a safe value for None and garbage and never raises.
"""
from __future__ import annotations

from stock_analyzer import scan_coverage
from stock_analyzer.constants import SCAN_UNREAD_OUTAGE_FRAC

MOVERS_LINE = "Breakout movers are decided on 🏠 Grow Today only."

LEADING_LIFT_LOG = (
    "scan: picks ranked without the leading-sector lift that 🏠 Grow Today adds "
    "(CronLeadingSectorsEmpty; disclose-only until the ~2027-01-15 re-run).")

_NO_SCAN_LOG = ("scan reach: couldn't tell which names were ranked "
                "(no read record / nothing expected).")
_UNCHECKED_SUFFIX = (" The read record was missing, so a mostly-unread outage couldn't be "
                     "checked.")


def _safe() -> dict:
    return {"state": "no_scan", "n_expected": 0, "n_not_ranked": 0, "not_ranked": [],
            "outage": False, "unread": None, "requested": None,
            "log_line": _NO_SCAN_LOG, "failure_detail": None}


def _plain(text) -> str:
    """Undo the `\\$` escape `scan_coverage` adds for markdown: this module's text is plain."""
    return str(text).replace("\\$", "$")


def universe_tickers(payload) -> list:
    """The sector universe's tickers, flattened from the resolved `sector_universe` payload
    (bucket label -> [tickers]). The payload's KEYS are bucket labels, not tickers. Order
    kept, duplicates dropped; [] for None or garbage. Never raises."""
    try:
        if not isinstance(payload, dict):
            return []
        out: list = []
        seen: set = set()
        for names in payload.values():
            if isinstance(names, (list, tuple, set, frozenset)):
                for t in names:
                    if isinstance(t, str) and t.strip() and t not in seen:
                        seen.add(t)
                        out.append(t)
        return out
    except Exception:
        return []


def scan_reach(df, *, universe_all, held) -> dict:
    """The scan frame's reach: which names weren't ranked, the outage verdict, the log line.

    `df` is the UNFILTERED scan frame (`scan_sectors`' result, attrs intact), `universe_all`
    the sector universe's tickers, `held` the owner's held tickers (left out, Grow surface).

    Returns {"state" (`sector_view`'s: all_ranked / some_not_ranked / no_scan), "n_expected",
    "n_not_ranked", "not_ranked": [(ticker, reason)], "outage": bool, "unread": int | None,
    "requested": int | None, "log_line": str, "failure_detail": str | None}.

    Outage = the record says the price download failed, or MORE than `SCAN_UNREAD_OUTAGE_FRAC`
    of the requested names are unread (strictly: exactly that share is not an outage). A frame
    with no usable read record (or one that requested nothing) is never an outage: the log says
    the outage couldn't be checked. Never raises."""
    try:
        view = scan_coverage.sector_view(
            df, universe_all=universe_all, watchlist=None, held=held,
            surface=scan_coverage.SURFACE_GROW)
        listed = view.get("not_ranked")
        rows = ([] if listed is None else
                [(_plain(r.get("ticker")), _plain(r.get("reason"))) for r in listed])
        state = view.get("state")
        n_expected = int(view.get("n_expected"))
        out = {"state": state, "n_expected": n_expected, "n_not_ranked": len(rows),
               "not_ranked": rows, "outage": False, "unread": None, "requested": None,
               "log_line": "", "failure_detail": None}

        rec = scan_coverage.read_record(df)
        requested = rec.get("requested") if rec else None
        if rec and requested is None:
            # A record with the requested list but no count: the list's length is the count.
            req_names = rec.get("requested_tickers")
            if isinstance(req_names, (list, tuple, set, frozenset)) and len(req_names) > 0:
                requested = len(req_names)
        checkable = bool(rec) and requested is not None and requested > 0
        if checkable:
            unread_names = rec.get("unread")
            unread = 0 if unread_names is None else len(unread_names)
            out["unread"], out["requested"] = unread, requested
            if rec.get("download_failed"):
                out["outage"] = True
                out["failure_detail"] = ("scan_download_failed: the sector scan's price "
                                         "download failed")
            elif unread > SCAN_UNREAD_OUTAGE_FRAC * requested:
                out["outage"] = True
                out["failure_detail"] = (
                    f"scan_mostly_unread: {unread} of {requested} sector-scan names couldn't "
                    f"be read (more than {SCAN_UNREAD_OUTAGE_FRAC:.0%}) -- the morning picks "
                    "were chosen from the rest")

        if state == "all_ranked":
            line = f"scan reach: all {n_expected} sector-scan names ranked."
        elif state == "some_not_ranked":
            names = ", ".join(f"{t} ({why})" for t, why in rows)
            line = (f"scan reach: {len(rows)} of {n_expected} sector-scan names not ranked "
                    f"this run: {names}")
        else:
            line = _NO_SCAN_LOG
        if not checkable and state in ("all_ranked", "some_not_ranked"):
            line += _UNCHECKED_SUFFIX
        out["log_line"] = line
        return out
    except Exception:
        return _safe()


def email_line(reach, *, watchlist_ok: bool) -> "str | None":
    """The one plain-text line the morning email carries about unranked scan names, or None
    (no reach, every name ranked, or no scan to compare). The base sentence says "in this
    email", not "today": a later re-scan the same day can still rank one of these names. The
    Watchlist clause rides only when the Watchlist part of the email actually ran
    (`watchlist_ok`); it doesn't point "below", since that section can render nothing on a
    pick-only morning. The renderer escapes it. Never raises."""
    try:
        if not reach or not isinstance(reach, dict):
            return None
        k, n = reach.get("n_not_ranked"), reach.get("n_expected")
        if reach.get("state") != "some_not_ranked" or not k or n is None:
            return None
        line = (f"{k} of {n} scan names weren't ranked this run, so none of them is a "
                "scan pick in this email.")
        if watchlist_ok is True:
            line += " 📋 Watchlist names are checked on their own."
        return line
    except Exception:
        return None

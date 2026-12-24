"""The scan lane's Watchlist run record (BuyWindowSplit Part 2 C2). Pure: no I/O, no clock.

Purpose. The 09:45 ET scan computes today's Watchlist Ready set once
(`compute_watchlist_entries`). C2 stores that set so later surfaces (the Home lane, Grow Today's
greyed list) can read what the scan decided without recomputing it. This commit is a SHADOW
write: nothing reads the record yet, no email, size or call changes with it.

Storage. One `alert_state` row, `cron_runner._WATCHLIST_RUN_ROW` = 13: the JSON record sits in
`last_fingerprint`, the ET day in `last_emailed_date`, no DDL (the row self-creates on upsert).
`stock_analyzer.db.load_alert_state_strict(13)` reads it back; `read_run` turns that read into
a status so a consumer can tell "no row" from "the DB was offline" from "yesterday's record".

Never downgrade (`merge_run`). The EDT 10:45 slot runs the scan a second time. A later run that
did NOT finish (failed / unchecked / db_unavailable) must not replace a same-day record that DID
(ok): the ok record is kept and the later run is noted in `later_run`. A later ok run replaces an
earlier ok one (the 10:45 recheck wins), and an earlier unfinished record never blocks a later
one.

None semantics. `state` is the decision; the lists carry it:
  * state "ok": `ready` / `trend_held` / `scanner_go_ready` are lists ([] = checked, none).
  * any other state: all three are None ("couldn't check"), never [].
`decode_run` and `read_run` never return [] and never raise: anything unreadable (including a
record whose lists don't match its state) is None / "unreadable", so a malformed row can never
read as a checked, empty Ready set.
"""
from __future__ import annotations

import json

VERSION = 1
STATES = ("ok", "unchecked", "failed", "db_unavailable")


def run_state(payload, crashed) -> str:
    """The state the scan's Watchlist run ended in.

    failed (crashed, or no payload) > db_unavailable (the watchlist / holdings read failed) >
    unchecked (a suppressing read failed: `entries_unchecked` non-empty, or `entries` /
    `still_ready` / `trend_held` could not be built, None) > ok."""
    if crashed or not isinstance(payload, dict):
        return "failed"
    if payload.get("reason") == "db_unavailable":
        return "db_unavailable"
    unchecked = payload.get("entries_unchecked")
    # `entries` None is the engine's "couldn't read" sentinel (only with db_unavailable); fail closed
    if (unchecked or payload.get("entries") is None or payload.get("still_ready") is None
            or payload.get("trend_held") is None):
        return "unchecked"
    return "ok"


def _item(row, asset_types):
    """{"ticker", "score", "asset_type"} from an entry / still-ready / trend-held item."""
    tk = str(row.get("ticker") or "").strip().upper()
    at = row.get("asset_type")
    if at is None and isinstance(asset_types, dict):
        at = asset_types.get(tk)
    return {"ticker": tk, "score": row.get("score"), "asset_type": at}


def build_run(payload, crashed, *, day, at_iso) -> dict:
    """The record for this run (`day` a date, `at_iso` the run's ET timestamp)."""
    state = run_state(payload, crashed)
    rec = {"v": VERSION, "day": day.isoformat() if hasattr(day, "isoformat") else str(day),
           "state": state, "at": at_iso, "ready": None, "trend_held": None,
           "scanner_go_ready": None, "later_run": None}
    if state != "ok":
        return rec
    types = payload.get("asset_types")
    by_ticker: dict = {}
    for src in (payload.get("entries"), payload.get("still_ready")):
        for row in (src if isinstance(src, list) else []):
            if isinstance(row, dict) and str(row.get("ticker") or "").strip():
                it = _item(row, types)
                by_ticker.setdefault(it["ticker"], it)
    rec["ready"] = [by_ticker[k] for k in sorted(by_ticker)]
    rec["trend_held"] = sorted(
        (_item(r, types) for r in payload["trend_held"]
         if isinstance(r, dict) and str(r.get("ticker") or "").strip()),
        key=lambda r: r["ticker"])
    go = payload.get("scanner_go_ready")
    # A missing key reads as unknown, not as "none": the engine always sets it when it set
    # trend_held, but a hand-built payload must not collapse a gap into [].
    rec["scanner_go_ready"] = (sorted({str(t).strip().upper() for t in go if str(t).strip()})
                               if isinstance(go, list) else None)
    return rec


def merge_run(prev, new) -> dict:
    """The record to store: never downgrade a same-day ok record.

    `prev` a decoded record (or None), `new` this run's record. If `prev` is the SAME day with
    state ok and `new` is not ok, `prev` is kept with `later_run = {"state", "at"}` of the
    unfinished run. Otherwise `new` (a later ok run replaces an earlier ok one)."""
    if (isinstance(prev, dict) and prev.get("state") == "ok"
            and prev.get("day") == new.get("day") and new.get("state") != "ok"):
        kept = dict(prev)
        kept["later_run"] = {"state": new.get("state"), "at": new.get("at")}
        return kept
    return new


def encode_run(rec) -> str:
    """Compact JSON, sorted keys."""
    return json.dumps(rec, sort_keys=True, separators=(",", ":"))


def decode_run(text):
    """The record, or None for anything that is not a well-formed record of this version
    (malformed JSON, a non-dict, a missing / unknown `v`, a missing day / state, a state outside
    the four). Never returns [] and never raises."""
    try:
        rec = json.loads(text)
    except Exception:
        return None
    if not isinstance(rec, dict) or rec.get("v") != VERSION:
        return None
    if not isinstance(rec.get("day"), str) or not rec.get("day"):
        return None
    state = rec.get("state")
    if state not in STATES:
        return None
    # the shape must match the state: an ok record carries three lists, any other state three
    # None (never []), so a hand-edited or half-written row can't read as a checked empty set
    lists = [rec.get(k) for k in ("ready", "trend_held", "scanner_go_ready")]
    if state == "ok":
        if not all(isinstance(v, list) for v in lists):
            return None
    elif any(v is not None for v in lists):
        return None
    return rec


def read_run(raw, day) -> dict:
    """{"status", "record"} from the strict DB read (`db.load_alert_state_strict`) for `day`.

    status: "offline" (raw None: the DB couldn't be read), "no_record" (no row), "unreadable"
    (the stored text did not decode), "other_day" (the record is for a different day), else the
    record's own state ("ok" / "unchecked" / "failed" / "db_unavailable"). `record` is the
    decoded record for "other_day" and the four states, else None."""
    if raw is None:
        return {"status": "offline", "record": None}
    if not isinstance(raw, dict):
        return {"status": "unreadable", "record": None}
    if not raw:
        return {"status": "no_record", "record": None}
    rec = decode_run(raw.get("last_fingerprint"))
    if rec is None:
        return {"status": "unreadable", "record": None}
    want = day.isoformat() if hasattr(day, "isoformat") else str(day)
    if rec.get("day") != want:
        return {"status": "other_day", "record": rec}
    return {"status": rec["state"], "record": rec}

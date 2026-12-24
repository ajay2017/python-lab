"""Pure capture of SnapTrade's own connection / refresh health (#34c, chunk C1).

`docs/plans/broker-connection-alarm-34c.md`. SnapTrade documents that a disabled
connection "can no longer access the latest data from the brokerage, but will
continue to return the last cached state", so a dead Robinhood link can read as
"no mismatch" everywhere the app compares the journal with the broker. This
module only RECORDS what SnapTrade says, once per broker run, so the evidence
(and the alarm's thresholds) are measured before any decision is built on them.

C1 decides nothing: no constant, no flag, no email, no UI. Everything here is
parsing and summarising, with no Streamlit, no database and no network.

C2a (the section "C2 respec" of the plan, owner bounds 2026-12-16) adds the
pure DECISION below the C1 code: `decide`, `caveat_drift`, the wording
functions and `email_decision`. Every threshold comparison lives here, against
constants imported from `stock_analyzer/constants.py`; `app.py` and
`cron_runner.py` compare only the returned state / caveat / reason strings.
Still no Streamlit, no database, no network. The wiring (System Trust row,
cron email, app surfaces) is outside this module.

Rules (owner-accepted defaults U1-U10, probe P1 of 2026-11-21):
- `holdings_unavailable` counts ONLY when it is True / "true". Healthy accounts
  return None (P1), so None must read as available, never as "couldn't check".
- A holdings stamp is a tz-aware UTC instant. A naive value is read as UTC. A
  date-only value carries no time of day and parses to None (never an invented
  midnight).
- The transactions `last_successful_sync` is date-only: it is kept as the UTC
  date it was given, never shifted to ET midnight (the probe's bogus "39.1 h").
- `disabled` counts only when it is True / "true". `any_disabled` covers every
  authorization SnapTrade lists; `any_linked_disabled` counts only a disabled
  connection that one of our accounts is attached to (its `id` equals an
  account's `brokerage_authorization`), so an old disabled authorization left
  behind by a reconnect doesn't read as a dead link forever. Ids are compared
  in-process and never stored.
- None = "couldn't check" is preserved wherever a call failed. `accounts_ok` /
  `connections_ok` are derived here from whether each payload was a usable list.
- Reading `positions_read_ok` and `snapshot_saved` together: both None / `snapshot_saved`
  None = positions were never attempted (accounts call failed, or no accounts
  linked); `positions_read_ok=False` + `snapshot_saved=False` = a PARTIAL (or total)
  read, so no snapshot was attempted; `positions_read_ok=True` + `snapshot_saved=False`
  = every read worked but the snapshot WRITE failed. C2 must word those two
  differently.

The connection verdict still never feeds `effective_capital` / `broker_frame` / `daily_budget` /
`margin`. Since LeverageLimits C5 (F-244f reversal, tightening only) the synced account's own
holdings refresh stamp is written on the cash row and read by `cash_as_of`. A stamp more than
`SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` before the save can only lower a basis, raise a leverage
gross, or withhold sizes.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from datetime import date, datetime, timedelta, timezone

from stock_analyzer.constants import (
    SNAPTRADE_BALANCE_STALE_HOURS,
    SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS,
    SNAPTRADE_TXN_LAG_FLAG_DAYS,
)
from stock_analyzer.market_time import ET as _ET

_UTC = timezone.utc

# A date with no time of day, e.g. "2026-11-19" or "20261119".
_DATE_ONLY = re.compile(r"^\d{4}-?\d{2}-?\d{2}$")
# Ids (UUIDs) and long digit runs (account numbers) never belong in a stored error.
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_LONG_DIGITS = re.compile(r"\b\d{6,}\b")

ERROR_MAX_CHARS = 160           # storage width of the `error` column (plan section 2)
POSITIONS_SIG_DECIMALS = 6      # quantity rounding so float noise can't change the signature
_JSON_DEPTH_LIMIT = 4


# ── defensive readers ────────────────────────────────────────────────────────
def _g(obj, key, default=None):
    """Field of a SDK object or dict, or `default`. Never raises."""
    if obj is None:
        return default
    try:
        return obj.get(key, default)
    except Exception:
        pass
    try:
        return getattr(obj, key, default)
    except Exception:
        return default


def _as_list(payload) -> list | None:
    """A payload as a list, or None when it is missing / not a sequence."""
    if payload is None:
        return None
    if isinstance(payload, (str, bytes, dict)):
        return None
    try:
        return list(payload)
    except Exception:
        return None


def _is_true(v) -> bool:
    """True only for the boolean True or the string "true" (any case)."""
    if v is True:
        return True
    return isinstance(v, str) and v.strip().lower() == "true"


def _is_nat_or_nan(v) -> bool:
    try:
        return v != v   # NaN and NaT are the only values unequal to themselves
    except Exception:
        return False


# ── parsing ──────────────────────────────────────────────────────────────────
def _to_utc(dt: datetime) -> datetime | None:
    if _is_nat_or_nan(dt):
        return None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC)


def parse_holdings_stamp(v) -> datetime | None:
    """A holdings `last_successful_sync` as a tz-aware UTC datetime, else None.

    An offset (or "Z") is converted to UTC; a naive datetime / string is read as
    UTC; a date-only value ("2026-11-19" or a `date`) is None, because it has no
    time of day and a midnight would be invented; junk / NaN / None is None."""
    try:
        if v is None or isinstance(v, bool):
            return None
        if isinstance(v, datetime):
            return _to_utc(v)
        if isinstance(v, date):
            return None
        if isinstance(v, str):
            s = v.strip()
            if not s or _DATE_ONLY.match(s):
                return None
            return _to_utc(datetime.fromisoformat(s.replace("Z", "+00:00").replace("z", "+00:00")))
        return None
    except Exception:
        return None


def parse_utc_date(v) -> date | None:
    """A `last_successful_sync` as the UTC calendar date it names, else None.

    "YYYY-MM-DD" is that date; a `date` is itself; a tz-aware datetime is
    converted to UTC and then truncated; a naive datetime is read as UTC. Never
    shifted to ET (the transactions field is date-only and lags 1-2 days)."""
    try:
        if v is None or isinstance(v, bool):
            return None
        if isinstance(v, datetime):
            dt = _to_utc(v)
            return None if dt is None else dt.date()
        if isinstance(v, date):
            return v
        if isinstance(v, str):
            s = v.strip()
            if not s:
                return None
            if _DATE_ONLY.match(s):
                d = s.replace("-", "")
                return date(int(d[:4]), int(d[4:6]), int(d[6:8]))
            dt = _to_utc(datetime.fromisoformat(s.replace("Z", "+00:00").replace("z", "+00:00")))
            return None if dt is None else dt.date()
        return None
    except Exception:
        return None


def positions_sig(positions_by_ticker) -> str | None:
    """A stable signature of the broker positions map the cron already builds.

    Sorted tickers, quantities rounded to `POSITIONS_SIG_DECIMALS` so float noise
    can't change it, sha256 hex (first 16 chars). None for a None input; an empty
    map has its own fixed value. Used to tell, across rows, whether SnapTrade's
    positions actually changed between two runs (does a call fetch live?)."""
    if positions_by_ticker is None:
        return None
    try:
        parts = []
        for tk, qty in dict(positions_by_ticker).items():
            try:
                q = float(qty)
            except Exception:
                q = float("nan")
            if math.isnan(q) or math.isinf(q):
                qs = str(q)
            else:
                qs = f"{round(q, POSITIONS_SIG_DECIMALS) + 0.0:.{POSITIONS_SIG_DECIMALS}f}"
            parts.append(f"{str(tk).strip().upper()}:{qs}")
        parts.sort()
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    except Exception:
        return None


# ── row building ─────────────────────────────────────────────────────────────
def _json_safe(v, depth: int = 0):
    """`v` reduced to JSON-serialisable types (dicts stay dicts). Never raises."""
    try:
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, int):
            return v
        if isinstance(v, float):
            return v if math.isfinite(v) else None
        if isinstance(v, (datetime, date)):
            return v.isoformat()
        if depth >= _JSON_DEPTH_LIMIT:
            return str(v)
        if hasattr(v, "items"):
            return {str(k): _json_safe(x, depth + 1) for k, x in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [_json_safe(x, depth + 1) for x in v]
        return str(v)
    except Exception:
        return None


def _iso(v) -> str | None:
    """A datetime as an ISO string WITH an offset (naive = UTC), else None."""
    try:
        if isinstance(v, datetime):
            dt = _to_utc(v) if (v.tzinfo is None or v.tzinfo.utcoffset(v) is None) else v
            return None if dt is None else dt.isoformat()
        if isinstance(v, str):
            dt = parse_holdings_stamp(v)
            return None if dt is None else dt.isoformat()
        return None
    except Exception:
        return None


def scrub_error(error) -> str | None:
    """`error` as short text with credentials, ids and account numbers removed."""
    if error is None:
        return None
    try:
        text = str(error)
        secrets = [os.environ.get("SNAPTRADE_CLIENT_ID", ""),
                   os.environ.get("SNAPTRADE_CONSUMER_KEY", "")]
        try:
            from stock_analyzer import snaptrade_client
            secrets.extend(snaptrade_client._snaptrade_app_creds())
        except Exception:
            pass
        for s in secrets:
            if s:
                text = text.replace(s, "[redacted]")
        text = _UUID.sub("[id]", text)
        text = _LONG_DIGITS.sub("[number]", text)
        text = " ".join(text.split())
        if not text:
            return None
        return text[:ERROR_MAX_CHARS]
    except Exception:
        return "error text unavailable"


def _auth_id(v) -> str | None:
    """A brokerage-authorization reference as a comparable string (a plain id, or an
    object / dict carrying `id`), else None. Compared in-process only."""
    if v is None:
        return None
    inner = _g(v, "id") if not isinstance(v, str) else None
    ref = v if inner is None else inner
    text = str(ref).strip()
    return text if text else None


def _holdings_of(account):
    return _g(_g(_g(account, "sync_status"), "holdings"), "last_successful_sync")


def holdings_stamp(account) -> datetime | None:
    """The account's holdings `last_successful_sync` as a tz-aware UTC datetime (SDK
    object or dict), else None: date-only, missing or junk. A naive value is read as
    UTC (`parse_holdings_stamp`). Never raises."""
    try:
        return parse_holdings_stamp(_holdings_of(account))
    except Exception:
        return None


def _unavailable_of(account):
    return _g(_g(_g(account, "sync_status"), "holdings"), "holdings_unavailable")


def _txn_stamp_of(account):
    return _g(_g(_g(account, "sync_status"), "transactions"), "last_successful_sync")


def summarize_status(*, accounts, connections, run_started_at, checked_at,
                     positions_read_ok, snapshot_saved, positions_sig,
                     error) -> dict:
    """The `broker_connection_status` row for one broker run, from the raw
    SnapTrade payloads (SDK objects or dicts). Every value is JSON-serialisable;
    nothing in it is an id or an account number; never raises.

    `None` in a derived field means "couldn't check" (that call failed), except
    `holdings_stamp_missing` / `holdings_refreshed_*` / `txn_refreshed_utc_date`,
    where None means no usable stamp was given."""
    acct_list = _as_list(accounts)
    conn_list = _as_list(connections)

    # Our accounts' authorization ids, compared with the connections' ids below.
    linked_ids: set[str] | None = None
    if acct_list is not None:
        linked_ids = set()
        for a in acct_list:
            aid = _auth_id(_g(a, "brokerage_authorization"))
            if aid is not None:
                linked_ids.add(aid)

    any_disabled = None
    n_disabled = None
    any_linked_disabled = None
    disabled_date = None
    freshness_modes = None
    if conn_list is not None:
        any_disabled = False
        n_disabled = 0
        freshness_modes = []
        first_date = None
        first_linked_date = None
        linked_hit = False
        for c in conn_list:
            freshness_modes.append(_json_safe(_g(c, "data_freshness_mode")))
            if _is_true(_g(c, "disabled")):
                d = _g(c, "disabled_date")
                d_txt = None if d is None else str(_json_safe(d))
                if not any_disabled:
                    first_date = d_txt
                any_disabled = True
                n_disabled += 1
                if linked_ids is not None and _auth_id(_g(c, "id")) in linked_ids:
                    if not linked_hit:
                        first_linked_date = d_txt
                    linked_hit = True
        disabled_date = first_linked_date if linked_hit else first_date
        # None unless both lists were read. Accounts that carry no authorization
        # reference at all give no way to link a connection to them, so that is
        # "can't tell" too, never a clean False.
        if linked_ids is not None and (linked_ids or not acct_list):
            any_linked_disabled = linked_hit

    any_unavailable = None
    oldest = newest = None
    stamp_missing = None
    txn_oldest = None
    if acct_list is not None:
        any_unavailable = False
        stamp_missing = 0
        stamps = []
        txn_dates = []
        for a in acct_list:
            if _is_true(_unavailable_of(a)):
                any_unavailable = True
            st = parse_holdings_stamp(_holdings_of(a))
            if st is None:
                stamp_missing += 1
            else:
                stamps.append(st)
            td = parse_utc_date(_txn_stamp_of(a))
            if td is not None:
                txn_dates.append(td)
        if stamps:
            oldest, newest = min(stamps), max(stamps)
        if txn_dates:
            txn_oldest = min(txn_dates)

    now_utc = datetime.now(_UTC).isoformat()
    return {
        "run_started_at": _iso(run_started_at) or now_utc,
        "checked_at": _iso(checked_at) or now_utc,
        "accounts_ok": acct_list is not None,
        "connections_ok": conn_list is not None,
        "n_accounts": None if acct_list is None else len(acct_list),
        "n_connections": None if conn_list is None else len(conn_list),
        "any_disabled": any_disabled,
        "n_disabled": n_disabled,
        "any_linked_disabled": any_linked_disabled,
        "disabled_date": disabled_date,
        "any_holdings_unavailable": any_unavailable,
        "holdings_refreshed_oldest": None if oldest is None else oldest.isoformat(),
        "holdings_refreshed_newest": None if newest is None else newest.isoformat(),
        "holdings_stamp_missing": stamp_missing,
        "txn_refreshed_utc_date": None if txn_oldest is None else txn_oldest.isoformat(),
        "freshness_modes": freshness_modes,
        "positions_read_ok": None if positions_read_ok is None else bool(positions_read_ok),
        "snapshot_saved": None if snapshot_saved is None else bool(snapshot_saved),
        "positions_sig": positions_sig if isinstance(positions_sig, str) else None,
        "error": scrub_error(error),
    }


def log_summary(row: dict) -> str:
    """A short one-line description of a status row for the cron log: accounts,
    disabled flag, the oldest holdings stamp in ET, whether the snapshot saved.
    Never raises."""
    try:
        from stock_analyzer.market_time import ET
        oldest = parse_holdings_stamp(_g(row, "holdings_refreshed_oldest"))
        oldest_txt = "n/a" if oldest is None else oldest.astimezone(ET).strftime("%a %b %d %I:%M %p ET")
        return (f"accounts={_g(row, 'n_accounts')} "
                f"any_linked_disabled={_g(row, 'any_linked_disabled')} "
                f"oldest_refresh={oldest_txt} snapshot_saved={_g(row, 'snapshot_saved')}")
    except Exception:
        return "summary unavailable"


# ═════════════════════════════════════════════════════════════════════════════
# C2a: the decision (plan section "C2 respec", owner bounds 2026-12-16)
# ═════════════════════════════════════════════════════════════════════════════
SYSTEM_TRUST_LABEL = "Robinhood connection — SnapTrade (checked by the broker sync)"
EMAIL_SUBJECT = "⚠️ DRISHTA: Robinhood connection needs a look"
CLEAR_FINGERPRINT = "clear"

# Fixed reason order. The first four are the ones that email (U2); a partial read
# and a snapshot that wasn't saved only warn on System Trust / Account (U3).
REASON_ORDER = ("disabled", "holdings_unavailable", "holdings_stale", "txn_lag",
                "partial_read", "snapshot_not_saved")
_EMAIL_REASONS = REASON_ORDER[:4]
_DOWN_REASONS = ("disabled", "holdings_unavailable")


def _tri(v):
    """True / False for a boolean or "true" / "false" text, None for anything else."""
    if v is True:
        return True
    if v is False:
        return False
    if isinstance(v, str):
        s = v.strip().lower()
        if s == "true":
            return True
        if s == "false":
            return False
    return None


def _to_int(v):
    """An int for an integer-like value, None for None / bool / NaN / junk."""
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, float) and not math.isfinite(v):
            return None
        return int(v)
    except Exception:
        return None


def _aware_utc(dt) -> datetime | None:
    """`dt` as an aware UTC datetime, or None when it is not an aware datetime.
    A naive `now` is refused rather than guessed: elapsed-time arithmetic needs an
    instant."""
    if not isinstance(dt, datetime) or _is_nat_or_nan(dt):
        return None
    try:
        if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
            return None
        return dt.astimezone(_UTC)
    except Exception:
        return None


def _empty_verdict() -> dict:
    return {
        "state": "unknown", "severity": "unknown",
        "reasons": [], "email_reasons": [], "email_clean": False, "caveat": None,
        "unknown_legs": [], "why": "",
        "checked_at": None, "holdings_refreshed_at": None, "holdings_age_hours": None,
        "txn_utc_date": None, "txn_lag_days": None, "disabled_date": None,
    }


def _early_unknown(v: dict, leg: str, *, severity: str = "unknown") -> dict:
    v["unknown_legs"] = [leg]
    v["severity"] = severity
    return v


def _decide(status, now, snapshot_captured_at) -> dict:
    v = _empty_verdict()
    if status is None:
        return _early_unknown(v, "row_missing")

    now_utc = _aware_utc(now)
    checked = parse_holdings_stamp(_g(status, "checked_at"))
    if now_utc is None or checked is None:
        return _early_unknown(v, "unreadable")
    v["checked_at"] = checked

    # A row the cron stopped refreshing grades warn, not unknown: a lane that
    # stops writing rows must not be able to silence the alarm.
    if now_utc - checked > timedelta(hours=SNAPTRADE_BALANCE_STALE_HOURS):
        return _early_unknown(v, "row_stale", severity="warn")

    snap = parse_holdings_stamp(snapshot_captured_at)
    if snap is not None and snap > checked:
        return _early_unknown(v, "snapshot_newer")

    accounts_ok = _tri(_g(status, "accounts_ok"))
    if accounts_ok is None:
        return _early_unknown(v, "unreadable")
    if accounts_ok is False:
        return _early_unknown(v, "accounts_failed")
    n_accounts = _to_int(_g(status, "n_accounts"))
    if n_accounts is None:
        return _early_unknown(v, "unreadable")
    if n_accounts == 0:
        return _early_unknown(v, "no_accounts")

    d = _g(status, "disabled_date")
    v["disabled_date"] = d.strip() if isinstance(d, str) and d.strip() else None

    reasons: list[str] = []
    unknown: list[str] = []

    # Disabled: only a disabled connection one of OUR accounts is attached to.
    linked = _tri(_g(status, "any_linked_disabled"))
    if linked is True:
        reasons.append("disabled")
    elif linked is None:
        unknown.append("link_unknown")

    # holdings_unavailable counts only when True (healthy accounts return None, P1).
    if _tri(_g(status, "any_holdings_unavailable")) is True:
        reasons.append("holdings_unavailable")

    # SnapTrade's own refresh age, judged at the row's own checked_at (elapsed
    # time between two instants, so DST-safe), strict: exactly the bound is clean.
    oldest = parse_holdings_stamp(_g(status, "holdings_refreshed_oldest"))
    newest = parse_holdings_stamp(_g(status, "holdings_refreshed_newest"))
    missing_n = _to_int(_g(status, "holdings_stamp_missing")) or 0
    stale = False
    if oldest is not None:
        age = checked - oldest
        v["holdings_refreshed_at"] = oldest
        v["holdings_age_hours"] = age.total_seconds() / 3600.0
        if age > timedelta(hours=SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS):
            reasons.append("holdings_stale")
            stale = True
    if not stale and (oldest is None or missing_n > 0):
        unknown.append("holdings_stamp_missing")

    # Fills feed lag: the SMALLER of the lag against the run's ET date and the
    # lag against SnapTrade's own newest holdings stamp's UTC date. Calendar days
    # on both sides, so the date-only field never meets a midnight instant.
    txn = parse_utc_date(_g(status, "txn_refreshed_utc_date"))
    if txn is None or newest is None:
        unknown.append("txn_unreadable")
    else:
        lag = min((checked.astimezone(_ET).date() - txn).days,
                  (newest.astimezone(_UTC).date() - txn).days)
        v["txn_utc_date"] = txn
        v["txn_lag_days"] = lag
        if lag >= SNAPTRADE_TXN_LAG_FLAG_DAYS:
            reasons.append("txn_lag")

    read_ok = _tri(_g(status, "positions_read_ok"))
    saved = _tri(_g(status, "snapshot_saved"))
    if read_ok is False:
        reasons.append("partial_read")
    elif read_ok is True and saved is False:
        reasons.append("snapshot_not_saved")

    v["reasons"] = reasons
    v["unknown_legs"] = unknown
    v["email_reasons"] = [r for r in reasons if r in _EMAIL_REASONS]
    if reasons:
        v["state"] = "flagged"
        v["severity"] = "down" if any(r in _DOWN_REASONS for r in reasons) else "warn"
    elif unknown:
        v["state"], v["severity"] = "unknown", "unknown"
    else:
        v["state"], v["severity"] = "clean", "ok"
    v["email_clean"] = v["state"] == "clean"
    # Only these two ever caveat the drift check; a fills lag or a partial read never do.
    if "disabled" in reasons:
        v["caveat"] = "disabled"
    elif "holdings_stale" in reasons or "holdings_unavailable" in reasons:
        v["caveat"] = "stale"
    return v


def decide(status, *, now, snapshot_captured_at=None) -> dict:
    """Is SnapTrade's Robinhood connection healthy, judged from the latest
    `broker_connection_status` row? Pure; never raises.

    `status` is the row (the DB dict, or `summarize_status` output) or None;
    `now` an AWARE datetime (a naive one reads as unreadable); the optional
    `snapshot_captured_at` is the positions snapshot's stamp.

    Order: None -> unknown `row_missing`; unreadable `checked_at` / `now` ->
    unknown `unreadable`; a row older than `SNAPTRADE_BALANCE_STALE_HOURS` ->
    unknown `row_stale` with severity "warn"; a snapshot newer than the row ->
    unknown `snapshot_newer`; accounts call failed -> unknown `accounts_failed`;
    no accounts -> unknown `no_accounts`. Then the legs, collected in the fixed
    order of `REASON_ORDER` (disabled, holdings_unavailable, holdings_stale,
    txn_lag, partial_read, snapshot_not_saved); a leg that can't be read adds an
    unknown leg (link_unknown, holdings_stamp_missing, txn_unreadable). Any
    reason -> "flagged"; else any unknown leg -> "unknown"; else "clean".

    Returns {state, severity, reasons, email_reasons, email_clean, caveat,
    unknown_legs, why, checked_at, holdings_refreshed_at, holdings_age_hours,
    txn_utc_date, txn_lag_days, disabled_date}. `severity` is "down" for
    disabled / holdings_unavailable, "warn" for any other reason and for
    `row_stale`, "ok" when clean, else "unknown". `caveat` is "disabled" /
    "stale" / None. Datetimes are aware UTC; `holdings_refreshed_at` is the
    oldest stamp. The connection verdict still never feeds `effective_capital` /
    `broker_frame` / `daily_budget` / `margin`. Since LeverageLimits C5 (F-244f reversal,
    tightening only) the synced account's own holdings refresh stamp is written on the cash row
    and read by `cash_as_of`. A stamp more than `SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS` before
    the save can only lower a basis, raise a leverage gross, or withhold sizes."""
    try:
        v = _decide(status, now, snapshot_captured_at)
    except Exception:
        v = _early_unknown(_empty_verdict(), "unreadable")
    try:
        v["why"] = _why(v)
    except Exception:
        v["why"] = ""
    return v


# ── drift caveat (monotonic) ─────────────────────────────────────────────────
def _connection_sub(conn) -> dict:
    """The JSON-safe `connection` sub-dict carried on a caveated drift verdict."""
    def _iso_or_none(x):
        dt = x if isinstance(x, datetime) else parse_holdings_stamp(x)
        return None if dt is None else dt.isoformat()
    reasons = _g(conn, "reasons")
    return {
        "caveat": _g(conn, "caveat"),
        "reasons": list(reasons) if isinstance(reasons, (list, tuple)) else [],
        "disabled_date": _g(conn, "disabled_date"),
        "holdings_refreshed_at": _iso_or_none(_g(conn, "holdings_refreshed_at")),
        "checked_at": _iso_or_none(_g(conn, "checked_at")),
    }


def caveat_drift(drift_verdict, conn):
    """`decide_drift_banner`'s verdict with the connection verdict laid over it.

    Monotonic: it only moves AWAY from clean. A clean verdict (`none` / reason
    `clean`) over a flagged connection (caveat "disabled" / "stale") becomes
    `stale_clean`, reason `connection_flagged`, plus a `connection` sub-dict;
    `drift` / `awaiting_sync` / `stale_clean` keep their state and gain the
    sub-dict. `unknown`, `none` / `no_holdings`, a connection that couldn't be
    checked or carries no caveat, and anything unreadable are returned
    unchanged (identity). The input is never mutated."""
    try:
        if not isinstance(drift_verdict, dict):
            return drift_verdict
        if _g(conn, "caveat") not in ("disabled", "stale"):
            return drift_verdict
        state = drift_verdict.get("state")
        if state == "none" and drift_verdict.get("reason") == "clean":
            out = dict(drift_verdict)
            out["state"], out["reason"] = "stale_clean", "connection_flagged"
            out["connection"] = _connection_sub(conn)
            return out
        if state in ("drift", "awaiting_sync", "stale_clean"):
            out = dict(drift_verdict)
            out["connection"] = _connection_sub(conn)
            return out
        return drift_verdict
    except Exception:
        return drift_verdict


# ── wording (plain text out; escaping happens at the HTML sink) ──────────────
def _as_dt(x) -> datetime | None:
    if isinstance(x, datetime):
        return _aware_utc(x) or parse_holdings_stamp(x)
    return parse_holdings_stamp(x)


def _fmt_et(dt) -> str:
    """Like "Mon Nov 17, 8:22 PM ET" (no zero padding on the day or hour)."""
    d = _as_dt(dt)
    if d is None:
        return "an unknown time"
    try:
        e = d.astimezone(_ET)
        return f"{e:%a %b} {e.day}, {e.hour % 12 or 12}:{e.minute:02d} {'AM' if e.hour < 12 else 'PM'} ET"
    except Exception:
        return "an unknown time"


def _fmt_day(x) -> str | None:
    d = parse_utc_date(x)
    return None if d is None else f"{d:%a %b} {d.day}"


def _fmt_since(x) -> str | None:
    d = parse_utc_date(x)
    return None if d is None else f"{d:%b} {d.day}, {d.year}"


def _hours_text() -> str:
    return f"{SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS:g}"


def _reason_sentence(reason: str, v) -> str:
    checked = _fmt_et(_g(v, "checked_at"))
    if reason == "disabled":
        since = _fmt_since(_g(v, "disabled_date"))
        return ("SnapTrade reports the Robinhood connection disabled"
                + (f" since {since}" if since else "")
                + ". Balances, positions and fills here may be an old copy. "
                  "Reconnect Robinhood in SnapTrade.")
    if reason == "holdings_unavailable":
        return "SnapTrade says Robinhood holdings are unavailable for at least one linked account."
    if reason == "holdings_stale":
        return (f"SnapTrade's own Robinhood refresh last ran {_fmt_et(_g(v, 'holdings_refreshed_at'))}, "
                f"more than {_hours_text()} hours before the {checked} check; it normally runs "
                "about once a day, so this copy may be out of date.")
    if reason == "txn_lag":
        day = _fmt_day(_g(v, "txn_utc_date")) or "an unknown date"
        lag = _g(v, "txn_lag_days")
        behind = f"{lag} days behind" if isinstance(lag, int) else "behind"
        return (f"SnapTrade's fills feed was last refreshed {day} (UTC date), {behind}, "
                "so recent fills may be missing here.")
    if reason == "partial_read":
        return (f"The {checked} broker sync couldn't read every linked account, "
                "so the positions snapshot was not updated.")
    if reason == "snapshot_not_saved":
        return (f"The {checked} broker sync read every linked account but couldn't "
                "save the positions snapshot.")
    return ""


def _unknown_why(leg: str, v) -> str:
    checked = _fmt_et(_g(v, "checked_at"))
    if leg == "row_missing":
        return ("no connection check could be read (the database didn't answer, "
                "or no broker sync has recorded one yet)")
    if leg == "row_stale":
        return (f"the last check is over {SNAPTRADE_BALANCE_STALE_HOURS:g} hours old, "
                "so the broker sync may have stopped recording")
    if leg == "accounts_failed":
        return f"SnapTrade didn't answer the connection check at {checked}"
    if leg == "no_accounts":
        return f"no linked accounts were found at {checked}"
    if leg == "snapshot_newer":
        return "the positions snapshot is newer than the last recorded check"
    if leg == "link_unknown":
        return f"the connection check at {checked} couldn't be matched to the linked accounts"
    if leg == "holdings_stamp_missing":
        return "SnapTrade gave no usable refresh time for every linked account"
    if leg == "txn_unreadable":
        return "the fills feed date wasn't readable"
    return "the latest broker sync didn't record a check"


def _seq(v, key) -> list:
    """`v[key]` as a list; an absent / non-sequence value is an empty list."""
    x = _g(v, key)
    return list(x) if isinstance(x, (list, tuple)) else []


def _why(v) -> str:
    state = _g(v, "state")
    if state == "clean":
        return "connection active"
    if state == "flagged":
        return " ".join(_reason_sentence(r, v) for r in _seq(v, "reasons"))
    legs = _g(v, "unknown_legs")
    return _unknown_why(legs[0] if legs else "unreadable", v)


def _caption(v) -> str:
    return "Connection health not checked: " + _unknown_why(
        (_g(v, "unknown_legs") or ["unreadable"])[0], v)


def _ok_detail(v) -> str:
    parts = ["connection active",
             f"SnapTrade's own refresh {_fmt_et(_g(v, 'holdings_refreshed_at'))}"]
    day = _fmt_day(_g(v, "txn_utc_date"))
    if day:
        parts.append(f"fills feed {day} (UTC date)")
    parts.append(f"checked {_fmt_et(_g(v, 'checked_at'))}")
    return " · ".join(parts)


def system_trust_row(v) -> dict:
    """The 🩺 System Trust ③ row for a verdict. Never raises."""
    try:
        state = _g(v, "state")
        severity = _g(v, "severity")
        if severity not in ("ok", "warn", "down", "unknown"):
            severity = "unknown"
        if state == "clean":
            detail = _ok_detail(v)
        elif state == "flagged":
            detail = _why(v)
        else:
            detail = _caption(v)
    except Exception:
        severity = "unknown"
        detail = "Connection health not checked: the latest broker sync didn't record a check"
    return {"source": "broker_connection", "label": SYSTEM_TRUST_LABEL,
            "severity": severity, "detail": detail}


def account_lines(v) -> list[str]:
    """Lines for 💰 Account under ⚡ Broker Sync. Flagged: one "⚠️ ..." line per
    reason. Clean: one plain sentence (appended to the ✅ line). Unknown: the
    "Connection health not checked: ..." caption. Never raises."""
    try:
        state = _g(v, "state")
        if state == "clean":
            return [f"SnapTrade's own Robinhood refresh: {_fmt_et(_g(v, 'holdings_refreshed_at'))} "
                    f"(checked {_fmt_et(_g(v, 'checked_at'))})."]
        if state == "flagged":
            lines = ["⚠️ " + _reason_sentence(r, v) for r in _seq(v, "reasons")]
            return lines or [_caption(v)]
        return [_caption(v)]
    except Exception:
        return ["Connection health not checked: the latest broker sync didn't record a check"]


def _caveat_fact(conn):
    """(fact, main_tail) for a caveated connection verdict, or None when `conn`
    carries no caveat. Shared by `drift_caveat_sentence` and
    `comparison_caveat_sentence`. May raise; callers guard."""
    caveat = _g(conn, "caveat")
    if caveat not in ("disabled", "stale"):
        return None
    reasons = _g(conn, "reasons")
    reasons = list(reasons) if isinstance(reasons, (list, tuple)) else []
    since = _fmt_since(_g(conn, "disabled_date"))
    if caveat == "disabled":
        fact = ("SnapTrade reports the Robinhood connection disabled"
                + (f" since {since}" if since else ""))
        main_tail = ", so it may be serving an old copy of your holdings"
    elif "holdings_unavailable" in reasons:
        fact = "SnapTrade says Robinhood holdings are unavailable for at least one linked account"
        main_tail = ", so that copy may be out of date"
    else:
        fact = f"SnapTrade's own Robinhood refresh last ran {_fmt_et(_g(conn, 'holdings_refreshed_at'))}"
        main_tail = " (it normally runs about once a day), so that copy may be out of date"
    return fact, main_tail


def comparison_caveat_sentence(conn, check) -> str:
    """One plain-text caveat line for a broker comparison on 💰 Account ("" when
    the connection carries no caveat). `check` names the comparison ("this drift
    check" / "this net capital check"). `conn` is a `decide` verdict or the
    `connection` sub-dict. Never raises."""
    try:
        parts = _caveat_fact(conn)
        if parts is None:
            return ""
        return f"ℹ️ {parts[0]}, so {check} may be comparing against an old copy at SnapTrade."
    except Exception:
        return ""


def drift_caveat_sentence(conn, asof) -> str:
    """The sentence Home puts on a caveated broker-drift verdict ("" when the
    connection carries no caveat). With `asof` (text or a datetime) it is the
    clean-verdict line "No broker mismatch as of {asof}, but ..."; with
    `asof=None` it is the shorter clause appended under a drift / awaiting
    verdict. `conn` is a `decide` verdict or the `connection` sub-dict. Never
    raises."""
    try:
        parts = _caveat_fact(conn)
        if parts is None:
            return ""
        fact, main_tail = parts
        if asof is None:
            return f"{fact}; part of this difference may be an old copy at SnapTrade, not your journal."
        asof_txt = _fmt_et(asof) if isinstance(asof, datetime) else str(asof)
        return (f"ℹ️ No broker mismatch as of {asof_txt}, but {fact}{main_tail}. "
                "Not a clean bill of health for right now. Details: 💰 Account → Broker Sync.")
    except Exception:
        return ""


# Shown when a connection-flagged "clean" drift verdict has no sentence to build
# (its connection sub-dict is missing or carries no caveat), so a returned
# "caption" tier never renders nothing.
CONNECTION_FLAGGED_FALLBACK = (
    "ℹ️ No broker mismatch at the last check, but SnapTrade's Robinhood connection "
    "needs a look. Not a clean bill of health for right now. "
    "Details: 💰 Account → Broker Sync."
)


def flagged_clean_sentence(conn, asof) -> str:
    """The Home caption for a clean drift verdict that `caveat_drift` turned into
    `stale_clean` / `connection_flagged`: `drift_caveat_sentence(conn, asof)`, or
    `CONNECTION_FLAGGED_FALLBACK` when that comes back empty. Never "". Never raises."""
    try:
        return drift_caveat_sentence(conn, asof) or CONNECTION_FLAGGED_FALLBACK
    except Exception:
        return CONNECTION_FLAGGED_FALLBACK


def drift_branch_caveat(state, conn) -> str:
    """The extra connection caption under a rendered Home drift banner, by state.
    `stale_clean` has no difference to explain, so it gets the comparison clause
    ("this check may be comparing against an old copy"); `drift` / `awaiting_sync`
    get the "part of this difference may be an old copy" clause; any other state,
    or a connection with no caveat, gets "". Plain text; never raises."""
    try:
        if state == "stale_clean":
            return comparison_caveat_sentence(conn, "this check")
        if state in ("drift", "awaiting_sync"):
            return drift_caveat_sentence(conn, None)
        return ""
    except Exception:
        return ""


def email_content(v) -> dict:
    """{"subject", "body"} (plain text) for the connection email: one sentence per
    emailing reason, the no-figure-changed line and the action. Never raises."""
    try:
        sentences = [_reason_sentence(r, v) for r in _seq(v, "email_reasons")]
    except Exception:
        sentences = []
    lines = [s for s in sentences if s]
    lines.append("")
    if _g(v, "caveat") in ("disabled", "stale"):
        lines.append("No figure was changed; the broker checks are marked as possibly stale until this clears.")
    else:
        lines.append("No figure was changed; recent Robinhood fills may be missing from "
                     "💰 Account → Broker Sync until SnapTrade's fills feed catches up.")
    lines.append("")
    lines.append("What to do: open 💰 Account → Broker Sync for the details; if SnapTrade shows "
                 "the connection disabled, reconnect Robinhood in SnapTrade.")
    return {"subject": EMAIL_SUBJECT, "body": "\n".join(lines)}


# ── email dedup ──────────────────────────────────────────────────────────────
def _fingerprint(v) -> str | None:
    """Sorted emailing reasons joined by "|", or None when the verdict has none."""
    reasons = _g(v, "email_reasons")
    if not isinstance(reasons, (list, tuple)) or not reasons:
        return None
    return "|".join(sorted(str(r) for r in reasons))


def email_decision(v, prior_state, prev_v) -> dict:
    """Whether the cron should email now and what to record. Never raises.

    `v` is this run's verdict, `prior_state` the stored fingerprint (a reasons
    string, "clear", or None when absent / unreadable), `prev_v` the previous
    row's verdict (None when there is none). Returns {"send": bool,
    "fingerprint": str | None}: for a send, the fingerprint to save AFTER
    delivery; for a clean verdict, "clear" (saved without an email) unless it is
    already stored; otherwise None.

    A flagged verdict with emailing reasons is suppressed only when the stored
    fingerprint equals this one AND the previous row was unknown or flagged with
    the same reasons. Entry, a reason change, a clean run in between, a missing
    previous row and an unreadable stored state all send: a repeat email costs
    less than a silenced one. Unknown and partial-only verdicts do nothing."""
    try:
        fp = _fingerprint(v)
        if fp is not None:
            prev_fp = _fingerprint(prev_v) if _g(prev_v, "state") == "flagged" else None
            prev_ok = isinstance(prev_v, dict) and (_g(prev_v, "state") == "unknown" or prev_fp == fp)
            if prior_state == fp and prev_ok:
                return {"send": False, "fingerprint": None}
            return {"send": True, "fingerprint": fp}
        if _g(v, "email_clean") is True:
            return {"send": False,
                    "fingerprint": None if prior_state == CLEAR_FINGERPRINT else CLEAR_FINGERPRINT}
        return {"send": False, "fingerprint": None}
    except Exception:
        try:
            fp = _fingerprint(v)
        except Exception:
            fp = None
        return {"send": fp is not None, "fingerprint": fp}

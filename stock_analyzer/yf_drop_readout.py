"""YfBatchDropsTicker measurement readout (F-353 step 2 -> step 3 decision).

READ-ONLY DIAGNOSTIC. Pure aggregation over ``yf_watch_hourly`` row dicts (the rows
``stock_analyzer/yf_watch.py`` writes; exported to CSV with docs/sql/yf-watch-export.sql
and fed in by scripts/yf_drop_readout.py). No DB, no network, no wiring: it changes no
gate, alert, recommendation or number the app shows.

PRE-REGISTERED 2026-12-19, BEFORE ANY DATA WAS SEEN (owner D5, docs/plans/yf-batch-drops.md
"C3" + "C3 AMENDMENT"). Never move these values after data is seen.

  Read on or after Fri 2027-01-08 (two weeks of rows).

  Decision-feeding sites (the only ones that get a verdict; DECISION_SITES):
    sector_returns, market_indices, macro_regime, cross_asset, factor_etfs, live_prices,
    scanner_sectors, scanner_movers, market_trend.
  The other seven watched sites are reported but get no verdict.

  Definitions (one yf.download call = one "call"; a row is one ET hour of one site;
  the row fields are written by stock_analyzer/yf_watch.py, which holds the full list):
    * dropped ticker: a requested ticker with no column or an all-NaN Close. A Close that
      is NaN on the last bar only ("stale") is NOT a drop: it is reported by kind and
      never enters any count below.
    * eligible call: requested >= 2 tickers and a non-empty frame came back (raised and
      empty-batch calls are not eligible). eligible_calls is the denominator of every
      percentage and of the NOT ENOUGH DATA floor, so single-ticker checks do not dilute it.
    * isolated call: 1 <= dropped < requested and (2 * dropped < requested or requested
      == 2); any other call with a drop (all dropped included) is an outage call, and so
      is an empty batch. A call that raised is in neither.
    * persistent ticker: hard-dropped in >= PERSISTENT_SHARE (80%) of that site's ELIGIBLE
      calls (>= 2 tickers requested, frame returned; `dropped_tickers` counts drops in
      eligible calls only) over the whole window (a delisted / dead symbol, not a Yahoo
      hiccup).
      CAVEAT: the denominator is the site's eligible calls, not the calls that requested
      that ticker, so for sites whose ticker list varies (live_prices, scanner_movers)
      the error leans toward a false BUILD (a ticker requested in few calls looks less
      persistent than it is).
    * isolated signature: each isolated call is recorded in `isolated_sets` as the sorted,
      comma-joined set of tickers it dropped. An isolated call is NON-PERSISTENT exactly
      when its signature holds at least one non-persistent ticker (a call that dropped a
      dead ticker AND a live one counts). Signature counts that overflowed into the
      "+more" key are NOT counted (conservative: they can only under-count).
    * distinct sessions: distinct ET dates (the first ten characters of hour_label) with
      at least one non-persistent isolated call.

  D5 step-3 trigger, per decision-feeding site:
    * eligible_calls < MIN_CALLS (50)                -> "NOT ENOUGH DATA"
    * else non-persistent isolated calls >= ISOLATED_CALL_PCT (2%) of eligible calls, OR
      on >= ISOLATED_SESSIONS (3) distinct sessions  -> "BUILD the re-request helper"
    * else                                           -> "no helper needed"
  Step 3 (the shared re-request helper) is built if ANY decision-feeding site says BUILD;
  if none does, step 3 closes.

  Other columns printed per site: calls, eligible calls, isolated_calls, outage_calls,
  isolated % of eligible calls, the by-kind totals (absent / all_nan / stale),
  batch_empty, raised, the persistent tickers, and the share of hour-rows with
  inflight_max > 1 among rows that had a drop vs among all rows (hourly rows cannot say
  it per call; inflight is diagnostic only).
"""
from __future__ import annotations

import json
from collections import defaultdict

# Pre-registered 2026-12-19 (module docstring). Measurement values, not app policy: they
# decide whether a helper is BUILT, never what the app recommends.
MIN_CALLS = 50
PERSISTENT_SHARE = 0.8
ISOLATED_CALL_PCT = 2.0
ISOLATED_SESSIONS = 3
DECISION_SITES = ("sector_returns", "market_indices", "macro_regime", "cross_asset",
                  "factor_etfs", "live_prices", "scanner_sectors", "scanner_movers",
                  "market_trend")

BUILD = "BUILD the re-request helper"
NO_HELPER = "no helper needed"
NOT_ENOUGH = "NOT ENOUGH DATA"

_MORE_KEY = "+more"
_INTS = ("calls", "raised", "batch_empty", "tickers_req", "absent", "all_nan", "stale",
         "drop_calls", "isolated_calls", "outage_calls", "inflight_max", "eligible_calls")


def _int(v) -> int:
    try:
        n = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return 0
    return n if n >= 0 else 0


def _count_map(m) -> dict:
    """{str: non-negative int} from a dict or a JSON string; {} on anything else."""
    if isinstance(m, str):
        try:
            m = json.loads(m) if m.strip() else {}
        except ValueError:
            m = {}
    return {str(k): _int(v) for k, v in m.items()} if isinstance(m, dict) else {}


def normalize_row(r) -> "dict | None":
    """A row dict (from a CSV: every value a string) -> typed row, or None when it has no
    site or hour_label. dropped_tickers / isolated_sets may be dicts or JSON strings."""
    if not isinstance(r, dict):
        return None
    site = str(r.get("site") or "").strip()
    label = str(r.get("hour_label") or "").strip()
    if not site or len(label) < 10:
        return None
    out = {"site": site, "hour_label": label, "date": label[:10],
           "service": str(r.get("service") or "").strip()}
    for k in _INTS:
        out[k] = _int(r.get(k))
    out["dropped_tickers"] = _count_map(r.get("dropped_tickers"))
    out["isolated_sets"] = _count_map(r.get("isolated_sets"))
    return out


def aggregate(raw_rows) -> dict:
    """{site: stats} over the normalized rows. Pure."""
    by_site: dict = defaultdict(list)
    for r in raw_rows or []:
        n = normalize_row(r)
        if n is not None:
            by_site[n["site"]].append(n)
    out = {}
    for site, rows in by_site.items():
        eligible = sum(r["eligible_calls"] for r in rows)
        ticker_calls: dict = defaultdict(int)
        for r in rows:
            for t, n in r["dropped_tickers"].items():
                if t != _MORE_KEY:
                    ticker_calls[t] += n
        persistent = sorted(t for t, n in ticker_calls.items()
                            if eligible > 0 and n >= PERSISTENT_SHARE * eligible)
        pset = set(persistent)
        nonpersistent = 0
        sessions: set = set()
        for r in rows:
            for sig, n in r["isolated_sets"].items():
                if sig == _MORE_KEY or n <= 0:
                    continue
                if any(t not in pset for t in sig.split(",") if t):
                    nonpersistent += n
                    sessions.add(r["date"])
        drop_rows = [r for r in rows if r["drop_calls"] > 0 or r["outage_calls"] > 0]
        out[site] = {
            "site": site,
            "calls": sum(r["calls"] for r in rows),
            "eligible_calls": eligible,
            "raised": sum(r["raised"] for r in rows),
            "batch_empty": sum(r["batch_empty"] for r in rows),
            "isolated_calls": sum(r["isolated_calls"] for r in rows),
            "outage_calls": sum(r["outage_calls"] for r in rows),
            "drop_calls": sum(r["drop_calls"] for r in rows),
            "absent": sum(r["absent"] for r in rows),
            "all_nan": sum(r["all_nan"] for r in rows),
            "stale": sum(r["stale"] for r in rows),
            "persistent": persistent,
            "isolated_nonpersistent": nonpersistent,
            "sessions": len(sessions),
            "rows": len(rows),
            "inflight_multi_rows": sum(1 for r in rows if r["inflight_max"] > 1),
            "drop_rows": len(drop_rows),
            "inflight_multi_drop_rows": sum(1 for r in drop_rows if r["inflight_max"] > 1),
        }
    return out


def verdict(stats: dict) -> str:
    """The pre-registered D5 verdict for ONE decision-feeding site's stats."""
    eligible = stats.get("eligible_calls", 0)
    if eligible < MIN_CALLS:
        return NOT_ENOUGH
    pct = 100.0 * stats.get("isolated_nonpersistent", 0) / eligible
    if pct >= ISOLATED_CALL_PCT or stats.get("sessions", 0) >= ISOLATED_SESSIONS:
        return BUILD
    return NO_HELPER


def _pct(n: int, d: int) -> str:
    return f"{100.0 * n / d:.2f}%" if d else "n/a"


def report(raw_rows) -> str:
    """The full printed readout: a per-site table, then one verdict line per
    decision-feeding site, then the overall step-3 line."""
    stats = aggregate(raw_rows)
    lines = ["YfBatchDropsTicker measurement readout (pre-registered 2026-12-19)", ""]
    if not stats:
        lines.append("No rows.")
        return "\n".join(lines)
    for site in sorted(stats):
        s = stats[site]
        tag = "decision-feeding" if site in DECISION_SITES else "report only"
        lines.append(f"{site} ({tag})")
        lines.append(
            f"  calls={s['calls']} eligible_calls={s['eligible_calls']} "
            f"isolated_calls={s['isolated_calls']} outage_calls={s['outage_calls']} "
            f"raised={s['raised']} batch_empty={s['batch_empty']} "
            f"isolated%={_pct(s['isolated_calls'], s['eligible_calls'])}")
        lines.append(
            f"  non-persistent isolated calls={s['isolated_nonpersistent']} "
            f"({_pct(s['isolated_nonpersistent'], s['eligible_calls'])} of eligible calls; "
            f"the verdict uses this); distinct sessions={s['sessions']}")
        lines.append(f"  by kind: absent={s['absent']} all_nan={s['all_nan']} stale={s['stale']}")
        lines.append(f"  persistent tickers: {', '.join(s['persistent']) or 'none'}")
        lines.append(
            f"  hour-rows with inflight_max > 1: all={s['inflight_multi_rows']}/{s['rows']} "
            f"({_pct(s['inflight_multi_rows'], s['rows'])}), "
            f"with a drop={s['inflight_multi_drop_rows']}/{s['drop_rows']} "
            f"({_pct(s['inflight_multi_drop_rows'], s['drop_rows'])})")
        lines.append("")
    lines.append("D5 verdicts (decision-feeding sites):")
    verdicts = {}
    for site in DECISION_SITES:
        v = verdict(stats[site]) if site in stats else NOT_ENOUGH
        verdicts[site] = v
        lines.append(f"  {site}: {v}")
    built = [s for s, v in verdicts.items() if v == BUILD]
    if built:
        lines.append(f"Step 3: BUILD the shared re-request helper (triggered by: {', '.join(built)}).")
    elif all(v == NO_HELPER for v in verdicts.values()):
        lines.append("Step 3: close it (no decision-feeding site triggered).")
    else:
        lines.append("Step 3: not decided (a site has NOT ENOUGH DATA and none triggered).")
    return "\n".join(lines)

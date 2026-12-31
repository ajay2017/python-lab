"""App-value test readout (docs/plans/app-value-test.md, approved and FROZEN 2026-12-31): T1 / P, PURE logic.

READ-ONLY MEASUREMENT. No DB, no network, no clock, no streamlit, no price fetch: the owner's CSV
exports, the benchmark Adj Close history, the read date and the cut come in as arguments (the
plumbing is scripts/app_value_readout.py). It changes no gate, alert, recommendation or number the
app shows. The output selects a BUILDING decision (plan section 4: which of four rows the owner applies),
never what the app recommends. Precedent: stock_analyzer/etf_up_day_readout.py (measurement values
live in the readout module, not in constants.py).

PINNED 2026-12-31, BEFORE ANY DATA. EVERY VALUE AND EVERY CHOICE BELOW (the plan values transcribed as
module constants, and P1 to P16) IS COMMITTED BEFORE THE FIRST RUN ON REAL DATA, THE PRE-READ CHECK
INCLUDED. NEVER MOVE ONE AFTER DATA IS SEEN.

Plan values (transcribed, none changed): window base 2026-09-10; cut = the last NYSE session before
the read; reads on or after 2027-02-15 and 2027-06-30 (second only if the first is CAN'T TELL);
benchmarks SPY and QQQ; NOT COMPUTABLE above 10% of sessions bridged or when any levered month's
interest is missing; SE = stdev(daily active) x sqrt(sessions); PASS at cumulative active >= +2 x SE;
FAIL at <= -1 x SE; otherwise CAN'T TELL; P FAIL on any margin call or forced liquidation in the
window; the section 2 grading at a fixed 30 sessions with N >= 10; the four decision rows
(DECISION_ROWS), first match wins in the order 1, 2, 3, 4.

OWNER ANSWERS (2026-12-31), each kept in ONE named place so a flip is a one-edit change:
  Q1 (owner 2026-12-31): "the lower of the two" = the lower VERDICT, order FAIL < CAN'T TELL < PASS
     (PASS needs both benchmarks to pass, FAIL if either fails). Place: `_VERDICT_RANK` and `vote()`.
  Q2 (owner 2026-12-31): a usable day is P3 below. Place: `row_unusable_reason()`.
  Q3 (owner 2026-12-31, a pinned FACT): there were NO deposits or withdrawals between 2026-09-10 and
     the read. Place: `OWNER_STATED_FLOWS_IN_WINDOW = 0` and `flows_contradicting_owner()`: an
     export that holds a deposit / withdrawal dated in the window contradicts the owner and the
     script stops with "Nothing was computed." (the flow arithmetic below still exists, so a real
     deposit can be handled if the owner ever restates the fact before a read).

PINNED CHOICES
  P1  Window. The 2026-09-10 row is the base; the first active return is for the first session after
      it; n_sessions = NYSE sessions in (2026-09-10, cut]. Rows before 09-10 are ignored.
  P2  Cut. The latest NYSE session strictly before the current read date (2027-02-15 -> Fri
      2027-02-12; 2027-06-30 -> Tue 2027-06-29). A later run reads the same data.
  P3  Usable row (Q2, owner 2026-12-31). An NYSE session, not masked by
      `account_row_trust.exclude_stale_rows`, passing `performance_review.valid_account_snapshot_row`
      (cash read on that ET date at or after 16:00), net_equity > 0 and leverage > 0, both finite.
      Anything else is "no net equity" for T1 and is bridged. It can only add bridged sessions, never
      invent an equity figure. A repaired row (repaired_at set, book matches the journal) is usable
      and its count is printed.
  P4  Leading / trailing sessions that cannot be bridged (no anchor before or after them) count as
      bridged and contribute no return.
  P5  Benchmark = Yahoo Adj Close (total return), because the account return includes dividends.
  P6  Benchmark gap. A missing SPY / QQQ bar at any interval endpoint aborts the run (BenchmarkGap);
      never bridged, never carried forward. P6b: cumulative = the arithmetic sum of interval actives.
  P7  SE with bridges: `se_estimate`. "sessions" in the plan's SE is S = the sessions covered by
      intervals (sum of k). Leading and trailing bridged sessions are excluded from S because they
      add no return. With no bridge it reduces exactly to stdev x sqrt(n). With a bridge, the
      per-session variance is estimated from each interval scaled by its length. Sample (n - 1)
      stdev, as statistics.stdev.
  P8  Dating. A flow or interest event dated d belongs to the interval (u, v] with u < d <= v (a
      weekend / holiday date lands in the next interval; a date on the base day or before it, or after
      the cut, is not used).
  P9  Unreadable flows abort (unknown type, NaN / non-positive / unreadable amount, unreadable date).
      Never dropped.
  P10 Interest add-back = negative-signed `interest` events from `canonical_income_events` (the owner's
      FEE rule included), as positive magnitudes. Earned interest stays in the account return. Fees
      are not added back.
  P11 Interest coverage = the Reports rule transcribed (`interest_gap_months`), over the masked frame,
      lo = the first session after the base, period end = the cut; proven equal to
      `period_attribution.reconcile_period` by a parity test.
  P12 Degenerate data. Fewer than 2 intervals, or SE <= 0, is NOT COMPUTABLE ("too few measured
      sessions"), never a PASS at 0 >= 0.
  P13 No outcome before the read. Before 2027-02-15 only coverage is printed.
  P14 NOT COMPUTABLE prints no T1 figures (an anti-tuning device).
  P15 No outlier filter, no fractional-share adjustment (before 2026-10-12 gross_book summed truncated
      shares), no frozen-cash detection (EodRowFrozenCash). Rows are read as stored. The largest
      actives are printed for visibility only.
  P16 Section 2 population. `engine_aligned` sales dated in (base, cut], one per (ticker, ET day). Adj
      Close on the sale day and on the 30th session after it, both for the name and for SPY. Leverage
      = the last usable row before the sale. Beta = exit_flicker_readout.beta (None -> listed, not
      imputed). N counts matured, graded sales.

KNOWN LIMITS (stated now so they cannot explain a result away later)
  Interest dated on or before the cut whose cash drop lands after the cut is added back without the
  drop (one posting, small next to the SE). Frozen-cash rows (EodRowFrozenCash) pass the usable-row
  test (P15). A broker flow that never reached account_flows (BrokerFlowIgnored) would read as a
  market gain; the owner states there were none (Q3).
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer import account_row_trust
from stock_analyzer.broker_sync import canonical_income_events, find_unreconciled_near_duplicates
from stock_analyzer.equity_drawdown import _parsed_flow_events
from stock_analyzer.performance_review import is_trading_day, valid_account_snapshot_row

# -- plan values (transcribed exactly from docs/plans/app-value-test.md) -------------------------
WINDOW_BASE = date(2026, 9, 10)
READ_DATES = (date(2027, 2, 15), date(2027, 6, 30))
BENCHMARKS = ("SPY", "QQQ")
PASS_SE_MULT = 2.0
FAIL_SE_MULT = 1.0
MAX_BRIDGED_PCT = 10
CONTEXT_HORIZON_SESSIONS = 30
CONTEXT_MIN_N = 10
_CMP_DECIMALS = 9            # float-noise guard on the boundary comparisons only, not a threshold

# Q3 (owner 2026-12-31): no deposits or withdrawals since the window base.
OWNER_STATED_FLOWS_IN_WINDOW = 0

PASS, FAIL, CANT_TELL, NOT_COMPUTABLE = "PASS", "FAIL", "CAN'T TELL", "NOT COMPUTABLE"

# Q1 (owner 2026-12-31): "the lower of the two" is the lower VERDICT.
_VERDICT_RANK = {FAIL: 0, CANT_TELL: 1, PASS: 2}

DECISION_ROWS = {
    1: "Protection fixes only (Act Today, stops, leverage limits), nothing else.",
    2: "Stop building buys. Close the buy-side queue; keep the protection layer, crons and pages as "
       "they are.",
    3: "Resume building, within the owner's monthly budget (§5).",
    4: "Maintenance continues: only C / H defects on 🏠 Grow Today and 🔴 Act Today, within the "
       "budget; the next read is 2027-06-30 with the same values.",
}

_FLOW_TYPES = ("baseline", "deposit", "withdrawal")


class InputError(ValueError):
    """Unreadable input: the script aborts with "Nothing was computed."."""


class BenchmarkGap(InputError):
    """A benchmark bar is missing at an interval endpoint (P6)."""


# -- small coercions ----------------------------------------------------------------------------

def _num(x) -> "float | None":
    """A finite float, else None (bool, NaN and inf excluded)."""
    if x is None or isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _to_date(v) -> "date | None":
    """A date from a date / datetime / Timestamp / 'YYYY-MM-DD...' text; None when unreadable."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def _present(v) -> bool:
    if v is None:
        return False
    try:
        if pd.isna(v):
            return False
    except (TypeError, ValueError):
        pass
    return str(v).strip() != ""


# -- calendar ------------------------------------------------------------------------------------

def current_read(today: date) -> "date | None":
    """The latest pre-registered read date on or before `today`, or None before the first. A run
    after the last read date reads the last one's data."""
    due = [r for r in READ_DATES if r <= today]
    return max(due) if due else None


def window_sessions(cut: date) -> "list[date]":
    """NYSE sessions in (WINDOW_BASE, cut], ascending. Empty when cut <= WINDOW_BASE."""
    out: "list[date]" = []
    d = WINDOW_BASE + timedelta(days=1)
    while d <= cut:
        if is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def session_after(d: date, n: int) -> date:
    """The n-th NYSE session strictly after `d`."""
    cur, left = d, n
    while left > 0:
        cur += timedelta(days=1)
        if is_trading_day(cur):
            left -= 1
    return cur


# -- flows and interest --------------------------------------------------------------------------

def validate_flows(flows: "list[dict]") -> "list[tuple[date, float]]":
    """The signed flow events [(date, +deposit / -withdrawal)], or InputError (P9). A `baseline` row
    is the anchor and not a flow. An unknown type, an unreadable date, or an unreadable, non-finite
    or non-positive amount on a deposit / withdrawal raises, naming the row. Nothing is dropped."""
    n_flows = 0
    for i, f in enumerate(flows):
        fid = f.get("id")
        label = f"flow row id {fid}" if _present(fid) else f"flow row #{i + 1}"
        t = str(f.get("flow_type") or "").strip().lower()
        if t not in _FLOW_TYPES:
            raise InputError(f"{label}: unknown flow_type {f.get('flow_type')!r}")
        if t == "baseline":
            continue
        if _to_date(f.get("flow_date")) is None:
            raise InputError(f"{label}: unreadable flow_date {f.get('flow_date')!r}")
        amt = _num(f.get("amount"))
        if amt is None:
            raise InputError(f"{label}: unreadable amount {f.get('amount')!r}")
        if amt <= 0:
            raise InputError(f"{label}: amount {amt} is not positive (stored positive by contract)")
        n_flows += 1
    parsed = _parsed_flow_events(flows)
    if len(parsed) != n_flows:        # belt and braces: the house parser dropped a row we accepted
        raise InputError("a flow row was dropped by the house flow parser")
    return parsed


def flows_contradicting_owner(parsed: "list[tuple[date, float]]", cut: date) -> "list[tuple[date, float]]":
    """The deposits / withdrawals dated in (WINDOW_BASE, cut]: the owner states there were none
    (Q3, OWNER_STATED_FLOWS_IN_WINDOW). A non-empty result contradicts the owner and stops the run."""
    return [(d, a) for d, a in parsed if WINDOW_BASE < d <= cut]


def interest_charges(income_events: "list[dict]") -> "list[tuple[date, float]]":
    """Margin-interest charges as [(event_date, positive magnitude to ADD BACK)], from the canonical
    income list (P10): `interest` events with a finite negative amount and a readable date. Earned
    interest (positive) is not added back."""
    out = []
    for e in canonical_income_events(list(income_events)):
        if str(e.get("event_type") or "").strip().lower() != "interest":
            continue
        a, d = _num(e.get("amount")), _to_date(e.get("event_date"))
        if a is None or a >= 0 or d is None:
            continue
        out.append((d, -a))
    return sorted(out)


def interest_near_duplicates(income_events: "list[dict]") -> int:
    """How many CSV / live income-event pairs `broker_sync.find_unreconciled_near_duplicates` flags
    where either side is an interest or fee row: a possible double-counted margin-interest posting
    (advisory, printed in the coverage block, never changes a figure)."""
    n = 0
    for pair in find_unreconciled_near_duplicates(list(income_events)):
        kinds = {str(pair[k].get("event_type") or "").strip().lower() for k in ("csv_event", "live_event")}
        if kinds & {"interest", "fee"}:
            n += 1
    return n


def interest_gap_months(masked_df: "pd.DataFrame", income_events: "list[dict]", cut: date) -> "list[str]":
    """Months whose margin interest is missing: the 📄 Reports rule
    (period_attribution.reconcile_period, interest_coverage_gap_months) transcribed with
    lo = the first day after WINDOW_BASE and the period end = `cut` (P11). A month M is a gap when
    (a) its last calendar day <= cut, (b) a VALID account row (NYSE session, valid_account_snapshot_row,
    from the masked frame) dated in [lo, cut] in M has cash < 0 (cash_balance, else net_equity -
    gross_book), and (c) the canonical list over ALL events holds no `interest` event with
    amount < 0 dated in M. Sorted "YYYY-MM"."""
    rec_months = set()
    for e in canonical_income_events(list(income_events)):
        if str(e.get("event_type") or "").strip().lower() != "interest":
            continue
        a, ed = _num(e.get("amount")), _to_date(e.get("event_date"))
        if a is not None and a < 0 and ed is not None:
            rec_months.add(ed.strftime("%Y-%m"))
    lo = WINDOW_BASE + timedelta(days=1)
    gap = set()
    for row in masked_df.to_dict("records"):
        d = _to_date(row.get("snapshot_date"))
        if d is None or not is_trading_day(d) or not valid_account_snapshot_row(row):
            continue
        if not (lo <= d <= cut):
            continue
        cash = _num(row.get("cash_balance"))
        if cash is None:
            ne, gb = _num(row.get("net_equity")), _num(row.get("gross_book"))
            cash = (ne - gb) if (ne is not None and gb is not None) else None
        m = d.strftime("%Y-%m")
        month_end = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        if cash is not None and cash < 0 and month_end <= cut and m not in rec_months:
            gap.add(m)
    return sorted(gap)


# -- usable rows, intervals ----------------------------------------------------------------------

def row_unusable_reason(row: "dict | None", excluded_reason: "str | None" = None) -> "str | None":
    """Why a day cannot anchor a return, else None (a usable day). THE single place for the Q2 rule
    (owner 2026-12-31, P3): not masked by exclude_stale_rows, passes valid_account_snapshot_row,
    net_equity > 0 and leverage > 0, both finite."""
    if excluded_reason is not None:
        return f"left out: {excluded_reason}"
    if row is None:
        return "no account record"
    if _num(row.get("net_equity")) is None:
        return "no equity figure"
    if not valid_account_snapshot_row(row):
        return "cash not read after that day's close"
    if _num(row.get("net_equity")) <= 0:
        return "no equity figure"
    lev = _num(row.get("leverage"))
    if lev is None or lev <= 0:
        return "no leverage figure"
    return None


def classify_sessions(acct_df: "pd.DataFrame", trades_df: "pd.DataFrame", cut: date) -> dict:
    """Mask first (account_row_trust.exclude_stale_rows), then judge every NYSE session in
    [WINDOW_BASE, cut]. Returns {"usable": {date: row}, "why_not": {date: reason},
    "ignored_non_session": [dates], "excluded": the mask's list, "repaired_used": int,
    "masked": the masked frame}. Rows before WINDOW_BASE or after `cut` are ignored; a row dated on a
    weekend or holiday is ignored and listed."""
    if acct_df is None:
        raise InputError("the account snapshot export was not provided")
    masked, excluded = account_row_trust.exclude_stale_rows(acct_df, trades_df)
    excl = {}
    for x in excluded:
        d = _to_date(x.get("snapshot_date"))
        if d is not None:
            excl[d] = x.get("reason")
    rows: "dict[date, dict]" = {}
    ignored = set()
    for r in masked.to_dict("records"):
        d = _to_date(r.get("snapshot_date"))
        if d is None or d < WINDOW_BASE or d > cut:
            continue
        if not is_trading_day(d):
            ignored.add(d)
            continue
        rows[d] = r
    days = ([WINDOW_BASE] if cut >= WINDOW_BASE else []) + window_sessions(cut)
    usable: "dict[date, dict]" = {}
    why_not: "dict[date, str]" = {}
    for d in days:
        reason = row_unusable_reason(rows.get(d), excl.get(d))
        if reason is None:
            usable[d] = rows[d]
        else:
            why_not[d] = reason
    return {
        "usable": usable, "why_not": why_not, "ignored_non_session": sorted(ignored),
        "excluded": excluded, "masked": masked,
        "repaired_used": sum(1 for r in usable.values() if _present(r.get("repaired_at"))),
    }


def build_intervals(usable: "dict[date, dict]", sessions: "list[date]",
                    why_not: "dict | None" = None) -> dict:
    """Anchors = the usable days in date order. An interval (u, v] runs between consecutive
    anchors and spans k >= 1 NYSE sessions. Bridged = every session that is not the END of an
    interval: interior sessions of a k > 1 interval (reason = why that day was unusable), leading
    sessions up to and including the first anchor when the base is unusable, and trailing sessions
    after the last anchor (P4). Returns {"intervals": [(u, v, k)], "bridged": [(date, reason)],
    "n_sessions": int, "s_covered": int}."""
    why = why_not or {}
    anchors = sorted(d for d in usable if d >= WINDOW_BASE)
    intervals = [(u, v, sum(1 for s in sessions if u < s <= v))
                 for u, v in zip(anchors, anchors[1:])]
    ends = set(anchors[1:])
    bridged = []
    for s in sessions:
        if s in ends:
            continue
        if not anchors:
            reason = "no usable record in the window"
        elif s <= anchors[0]:
            reason = "no usable record before it to measure from"
        elif s > anchors[-1]:
            reason = "no usable record after it"
        else:
            reason = why.get(s, "no account record")
        bridged.append((s, reason))
    return {"intervals": intervals, "bridged": bridged, "n_sessions": len(sessions),
            "s_covered": sum(k for _, _, k in intervals)}


def interval_active(u_row: dict, v_row: dict, flow_sum: float, interest_addback: float,
                    bench_u: float, bench_v: float) -> dict:
    """One interval's returns as fractions. r_acct = (E_v - E_u - flow_sum + interest_addback) / E_u;
    r_bench = L_u x (bench_v / bench_u - 1), L_u the last known leverage; active = r_acct - r_bench."""
    e_u, e_v, lev = _num(u_row.get("net_equity")), _num(v_row.get("net_equity")), _num(u_row.get("leverage"))
    if e_u is None or e_v is None or lev is None or e_u <= 0:
        raise InputError("interval_active needs finite net_equity and leverage on usable rows")
    r_acct = (e_v - e_u - flow_sum + interest_addback) / e_u
    r_bench = lev * (bench_v / bench_u - 1.0)
    return {"r_acct": r_acct, "r_bench": r_bench, "active": r_acct - r_bench}


# -- statistics and verdict ----------------------------------------------------------------------

def se_estimate(obs: "list[tuple[float, int]]") -> "float | None":
    """obs = [(active_i, k_i)]. n = len(obs), S = sum(k_i); None when n < 2.
    mu = sum(a_i) / S; var = sum((a_i - k_i x mu)^2 / k_i) / (n - 1); SE = sqrt(var) x sqrt(S).
    With every k_i == 1 this equals statistics.stdev(a) x sqrt(n) (the plan's formula) (P7)."""
    n = len(obs)
    if n < 2:
        return None
    s_total = sum(k for _, k in obs)
    mu = math.fsum(a for a, _ in obs) / s_total
    var = math.fsum((a - k * mu) ** 2 / k for a, k in obs) / (n - 1)
    return math.sqrt(var) * math.sqrt(s_total)


def t1_verdict(cum: float, se: "float | None") -> str:
    """PASS at cum >= +2 x SE, FAIL at cum <= -1 x SE (both inclusive), else CAN'T TELL. SE None or
    <= 0 is NOT COMPUTABLE (P12). Comparisons are rounded to _CMP_DECIMALS (float noise only)."""
    if se is None or not math.isfinite(se) or se <= 0:
        return NOT_COMPUTABLE
    c, s = round(cum, _CMP_DECIMALS), round(se, _CMP_DECIMALS)
    if c >= round(PASS_SE_MULT * s, _CMP_DECIMALS):
        return PASS
    if c <= -round(FAIL_SE_MULT * s, _CMP_DECIMALS):
        return FAIL
    return CANT_TELL


def vote(verdicts: "dict[str, str]") -> str:
    """Q1 (owner 2026-12-31): the LOWER VERDICT of the benchmarks, FAIL < CAN'T TELL < PASS. Any
    NOT COMPUTABLE verdict makes the vote NOT COMPUTABLE."""
    vals = list(verdicts.values())
    if not vals or any(v == NOT_COMPUTABLE for v in vals):
        return NOT_COMPUTABLE
    return min(vals, key=lambda v: _VERDICT_RANK[v])


def computability(n_sessions: int, n_bridged: int, gap_months: "list[str]",
                  n_obs: int, se_by_bench: dict) -> "tuple[bool, list[str]]":
    """(computable, reasons): every reason that applies, in fixed text. Bridged share is an integer
    test, so exactly MAX_BRIDGED_PCT percent is computable."""
    reasons = []
    if n_sessions == 0:
        reasons.append("no sessions in the window yet")
    elif n_bridged * 100 > MAX_BRIDGED_PCT * n_sessions:
        reasons.append(f"{n_bridged} of {n_sessions} sessions bridged "
                       f"({100.0 * n_bridged / n_sessions:.1f}%, more than {MAX_BRIDGED_PCT}%)")
    if gap_months:
        reasons.append(f"margin interest not recorded for {', '.join(gap_months)} "
                       "(📄 Reports' interest coverage)")
    if n_obs < 2 or any(se is None or se <= 0 for se in se_by_bench.values()):
        reasons.append("too few measured sessions to estimate the uncertainty")
    return (not reasons), reasons


def decision_row(p_fail: bool, t1: str) -> "tuple[int, str]":
    """The first plan section 4 row that matches: P FAIL beats everything (NOT COMPUTABLE included)."""
    if p_fail:
        n = 1
    elif t1 == FAIL:
        n = 2
    elif t1 == PASS:
        n = 3
    else:
        n = 4
    return n, DECISION_ROWS[n]


# -- orchestration -------------------------------------------------------------------------------

def _route(events: "list[tuple[date, float]]", intervals: list, cut: date) -> dict:
    """Sum dated events into the interval (u, v] holding their date (P8)."""
    sums = [0.0] * len(intervals)
    used, unused, outside = [], [], 0
    for d, a in events:
        if d <= WINDOW_BASE or d > cut:
            outside += 1
            continue
        for i, (u, v, _k) in enumerate(intervals):
            if u < d <= v:
                sums[i] += a
                used.append((d, a))
                break
        else:
            unused.append((d, a))
    return {"sums": sums, "used": used, "unused": unused, "outside": outside}


def coverage(acct_df, trades_df, flows: "list[dict]", income_events: "list[dict]", cut: date) -> dict:
    """Everything that needs no benchmark: sessions, usable rows, intervals, bridging, flows,
    interest and the interest-gap months. This is all a PRE-READ CHECK may show (P13)."""
    sessions = window_sessions(cut)
    parsed = validate_flows(flows)
    charges = interest_charges(income_events)
    cls = classify_sessions(acct_df, trades_df, cut)
    br = build_intervals(cls["usable"], sessions, cls["why_not"])
    fl = _route(parsed, br["intervals"], cut)
    it = _route(charges, br["intervals"], cut)
    left_out = sorted({d for d in (_to_date(x.get("snapshot_date")) for x in cls["excluded"])
                       if d is not None and WINDOW_BASE <= d <= cut})
    n_b = len(br["bridged"])
    return {
        "cut": cut, "sessions": sessions, "n_sessions": br["n_sessions"],
        "usable": cls["usable"], "why_not": cls["why_not"], "intervals": br["intervals"],
        "bridged": br["bridged"], "n_bridged": n_b,
        "bridged_pct": (100.0 * n_b / br["n_sessions"]) if br["n_sessions"] else None,
        "s_covered": br["s_covered"], "ignored_non_session": cls["ignored_non_session"],
        "left_out_dates": left_out, "repaired_used": cls["repaired_used"],
        "gap_months": interest_gap_months(cls["masked"], income_events, cut),
        "flows_parsed": parsed, "flow_sums": fl["sums"], "flows_used": fl["used"],
        "flows_unused": fl["unused"], "flows_outside": fl["outside"],
        "interest_sums": it["sums"], "interest_used": it["used"],
        "interest_total": math.fsum(a for _, a in it["used"]),
        "interest_unused": it["unused"], "interest_outside": it["outside"],
        "interest_near_duplicates": interest_near_duplicates(income_events),
    }


def _bar(bench: dict, sym: str, d: date) -> float:
    closes = bench.get(sym)
    v = None if closes is None else _num(closes.get(d))
    if v is None or v <= 0:
        raise BenchmarkGap(f"no {sym} close for {d.isoformat()} (an interval endpoint)")
    return v


def compute_t1(acct_df, trades_df, flows: "list[dict]", income_events: "list[dict]",
               bench: "dict[str, dict[date, float]]", cut: date, *, read: date) -> dict:
    """The T1 result: coverage plus, per benchmark, the cumulative active return, the SE and the
    verdict; the vote; computability and its reasons. When NOT COMPUTABLE no figure is returned
    (P14: `per_bench` is empty and `figures_withheld` is True). Raises InputError (flows, accounts)
    and BenchmarkGap (a missing bar at an interval endpoint, P6). P13: `read` must be one of
    READ_DATES and `cut` strictly before it, else InputError (no outcome before a read)."""
    if read not in READ_DATES or not cut < read:
        raise InputError(f"compute_t1 needs a read date in {[r.isoformat() for r in READ_DATES]} and a "
                         f"cut before it (read {read!r}, cut {cut.isoformat()}): no T1 figure before a read")
    cov = coverage(acct_df, trades_df, flows, income_events, cut)
    usable, intervals = cov["usable"], cov["intervals"]
    obs: "dict[str, list]" = {x: [] for x in BENCHMARKS}
    detail: "list[dict]" = []
    for i, (u, v, k) in enumerate(intervals):
        for x in BENCHMARKS:
            r = interval_active(usable[u], usable[v], cov["flow_sums"][i], cov["interest_sums"][i],
                                _bar(bench, x, u), _bar(bench, x, v))
            obs[x].append((r["active"], k))
            if x == BENCHMARKS[0]:
                detail.append({"u": u, "v": v, "k": k, "active": r["active"]})
    figures = {}
    for x in BENCHMARKS:
        cum = math.fsum(a for a, _ in obs[x])
        se = se_estimate(obs[x])
        figures[x] = {"cum": cum, "se": se, "verdict": t1_verdict(cum, se),
                      "pass_line": None if se is None else PASS_SE_MULT * se,
                      "fail_line": None if se is None else -FAIL_SE_MULT * se}
    computable, reasons = computability(
        cov["n_sessions"], cov["n_bridged"], cov["gap_months"], len(intervals),
        {x: figures[x]["se"] for x in BENCHMARKS})
    out = dict(cov)
    out.update({"computable": computable, "reasons": reasons, "per_bench": {}, "largest": [],
                "closes": {}, "figures_withheld": not computable})
    if computable:
        out["per_bench"] = figures
        out["largest"] = sorted(detail, key=lambda r: -abs(r["active"]))[:5]
        u0, v1 = intervals[0][0], intervals[-1][1]
        out["closes"] = {x: (u0, _bar(bench, x, u0), v1, _bar(bench, x, v1)) for x in BENCHMARKS}
        out["vote"] = vote({x: figures[x]["verdict"] for x in BENCHMARKS})
    else:
        out["vote"] = NOT_COMPUTABLE
    return out


# -- section 2 context (no vote) -----------------------------------------------------------------

def context_sales(classified: "list[dict]", usable: "dict[date, dict]", cut: date) -> "list[dict]":
    """The section 2 population (P16): F-256 `engine_aligned` sells dated on an NYSE session in
    (WINDOW_BASE, cut], one per (ticker, sell_date). `end` = the CONTEXT_HORIZON_SESSIONS-th NYSE
    session after the sale, mature iff end <= cut; `lev` = the leverage of the last usable row dated
    strictly before the sale (None when there is none)."""
    seen, out = set(), []
    for r in classified:
        if r.get("bucket") != "engine_aligned":
            continue
        sd, tk = _to_date(r.get("sell_date")), str(r.get("ticker") or "").strip().upper()
        if sd is None or not tk or not is_trading_day(sd) or not (WINDOW_BASE < sd <= cut):
            continue
        if (tk, sd) in seen:
            continue
        seen.add((tk, sd))
        end = session_after(sd, CONTEXT_HORIZON_SESSIONS)
        prior = [d for d in usable if d < sd]
        lev = _num(usable[max(prior)].get("leverage")) if prior else None
        out.append({"ticker": tk, "sell_date": sd, "end": end, "mature": end <= cut, "lev": lev})
    return sorted(out, key=lambda r: (r["sell_date"], r["ticker"]))


def sale_grade(name_d, name_end, spy_d, spy_end, lev, beta) -> "float | None":
    """Percent: 100 x [(name_end / name_d - 1) - lev x beta x (spy_end / spy_d - 1)]. None when any
    input is missing or not a finite positive number. POSITIVE = the name beat its benchmark after
    the sale (the sale cost money); NEGATIVE = the sale protected money."""
    vals = [_num(v) for v in (name_d, name_end, spy_d, spy_end, lev, beta)]
    if any(v is None or v <= 0 for v in vals):
        return None
    nd, ne, sd, se, lv, bt = vals
    return 100.0 * ((ne / nd - 1.0) - lv * bt * (se / sd - 1.0))


def context_summary(grades: "list[float]") -> dict:
    """{n, read, mean, median, share_protected_pct, text}. Fewer than CONTEXT_MIN_N grades is no read."""
    n = len(grades)
    if n < CONTEXT_MIN_N:
        return {"n": n, "read": False, "mean": None, "median": None, "share_protected_pct": None,
                "text": f"fewer than {CONTEXT_MIN_N} graded sales: no read"}
    return {"n": n, "read": True, "mean": statistics.fmean(grades), "median": statistics.median(grades),
            "share_protected_pct": 100.0 * sum(1 for g in grades if g < 0) / n, "text": ""}

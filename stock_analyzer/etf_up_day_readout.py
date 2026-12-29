"""Fund up-day rule SHADOW readout (EtfBuyBarSplit Q2, gate id G-41): pre-registration and PURE logic.

READ-ONLY MEASUREMENT. No DB, no network, no price fetch, no wiring: it changes no gate, alert,
recommendation or number the app shows. The fetch / script that feeds it (gate_suppressions rows,
fund Adj Close history, Grow's recommendations rows) comes before the first read date and is not
part of this module. Precedent: stock_analyzer/yf_drop_readout.py (measurement values live in the
readout module, not in constants.py; they decide whether a policy change is PROPOSED, never what
the app recommends).

PRE-REGISTERED 2026-12-29, BEFORE ANY DATA WAS SEEN (owner answers 2026-12-29; adversarial Opus pass
2026-12-29). NEVER MOVE THESE VALUES AFTER DATA IS SEEN. First shadow session = the first cron
session after deploy (to be recorded at C5).

Why this rule and not the first draft: the first draft (N >= 10 sessions, median waiting cost
>= +0.5%, > 0 on >= 60%) returned RELAX about 49% of the time on a zero-drift random walk, because
stopping at the first up day inflates the median. The baseline with NO real cost, measured on the
same stopping rule, is median +0.57% and > 0 on 64% of episodes (NO_COST_BASELINE, printed beside
the result for reference only, never in the verdict).

RULE TEXT
  Population: gate_suppressions rows, gate_id G-41, source "cron", lane "shadow"; fund rows =
    ticker != "__MARKET__"; only rows whose suppressed_at, in ET, is before 10:45 on their
    rec_date (keeps the 09:45 run in EST and EDT; a 10:45 EDT re-run can't add names). Per
    session keep ONE fund row: highest composite_score, ticker A->Z on ties.
  Comparison session for a kept session S: the first later NYSE session with a G-41 __MARKET__
    marker (same pre-10:45 filter) whose tone is "bull"; if none within CAP_SESSIONS (20)
    sessions, the CAP_SESSIONS-th session after S.
  Episodes: walk kept sessions by date; an episode starts at a kept session and ends at its
    comparison session; kept sessions before that comparison session belong to it; the next kept
    session after it starts a new episode. One cost per episode, from its first session and that
    session's fund.
  Same-day pick: if Grow picked that fund on the episode's first session (a recommendations
    new_pick row, asset_type etf, any source), cost = 0 and the episode is kept.
  Maturity: an episode counts only if its first session is >= MATURITY_SESSIONS (20) NYSE
    sessions before the last available close at the read (by date, never by outcome).
  Waiting cost = fund Adj Close at the comparison session / fund Adj Close at the first session
    - 1 (Adj Close on both legs), in percent. Unpriceable episodes are counted and listed,
    never imputed.
  Verdict: N = matured priced episodes. N < 20 -> NOT ENOUGH DATA. N >= 20 AND mean >= +0.5%
    AND mean >= 2.0 x (sample sd / sqrt(N)) -> RELAX (propose option C, "not a bear day", to
    the owner; planner first). Otherwise KEEP (up days only). All comparisons inclusive (>=).
  Reported, never in the verdict: median and share > 0 beside the no-cost baseline (+0.57% /
    64%); flat trend-clear sessions (markers with tone flat) and how many held a fund; how many
    episodes ended with Grow picking that fund or a same-group fund.
  Pre-registered limitations: the shadow skips the news Skip, earnings caution, G-06 beta, the
    G-39g group-cap final pass and the price-dispute check; the compat upsert path overwrites
    payload columns but keeps suppressed_at; if the 09:45 run fails, a 10:45 row is excluded by
    the time filter (a lost session, not a mis-timed one); a bull session on which the fund lane
    didn't run (the ETF registry couldn't be resolved) writes no marker, so it is not a comparison
    session and that episode runs on to the next bull marker (the next day Grow could have bought).
  Reads: on or after 2027-02-15 (a holiday; expected NOT ENOUGH DATA, its value is confirming
    the rows are written and the funds are priceable), on or after 2027-06-30, sunset
    2027-12-31 closing as KEEP.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, time, timedelta

from stock_analyzer.market_time import ET

# ── pre-registered values (module docstring) ────────────────────────────────
MIN_EPISODES = 20
MIN_MEAN_COST_PCT = 0.5
MIN_T = 2.0
CAP_SESSIONS = 20
MATURITY_SESSIONS = 20
CUTOFF_ET = time(10, 45)

NOT_ENOUGH = "NOT ENOUGH DATA"
RELAX = "RELAX: propose option C (not a bear day) to the owner, planner first"
KEEP = "KEEP up days only"

# The no-cost baseline on the same stopping rule (zero-drift simulation): (median %, share > 0 in %).
# Printed for reference only; never an input to the verdict.
NO_COST_BASELINE_MEDIAN_PCT = 0.57
NO_COST_BASELINE_SHARE_POSITIVE_PCT = 64.0
NO_COST_BASELINE = (NO_COST_BASELINE_MEDIAN_PCT, NO_COST_BASELINE_SHARE_POSITIVE_PCT)

# Ledger identifiers (text, not thresholds).
GATE_ID = "G-41"
LANE = "shadow"
SOURCE = "cron"
MARKET_TICKER = "__MARKET__"
TONE_BULL = "bull"
TONE_FLAT = "flat"


# ── small coercers ──────────────────────────────────────────────────────────
def _to_date(v) -> "date | None":
    """A plain date from a date / datetime / ISO text (first 10 chars); None otherwise."""
    if v is None:
        return None
    try:
        if isinstance(v, datetime):
            return v.date()
        if isinstance(v, date):
            return v
        return date.fromisoformat(str(v).strip()[:10])
    except (TypeError, ValueError):
        return None


def _stamp_et(v) -> "datetime | None":
    """`suppressed_at` as an aware datetime in ET, or None when it is missing, unparseable or
    naive (a stamp without a zone can't be placed against the 10:45 cut-off: excluded, never
    guessed). The column is timestamptz, stored and returned in UTC."""
    if v is None:
        return None
    try:
        if isinstance(v, datetime):
            dt = v
        else:
            s = str(v).strip()
            if not s:
                return None
            dt = datetime.fromisoformat(s.replace("Z", "+00:00").replace("z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt != dt or dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:   # NaT / naive
        return None
    try:
        return dt.astimezone(ET)
    except (ValueError, OverflowError):
        return None


def _num(x) -> "float | None":
    """A finite float, else None (bool and NaN/inf excluded)."""
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _ticker(v) -> str:
    return str(v or "").strip().upper()


def is_marker(row) -> bool:
    """True for the per-session `__MARKET__` marker row."""
    return isinstance(row, dict) and _ticker(row.get("ticker")) == MARKET_TICKER


# ── 1. population filter ────────────────────────────────────────────────────
def keep_row(row) -> bool:
    """True for a G-41 / cron / shadow row (a fund row OR the `__MARKET__` marker) whose
    `suppressed_at` is, in ET, on its `rec_date` and before CUTOFF_ET (10:45). A missing,
    naive or unparseable stamp or `rec_date` is excluded (a lost session, not a mis-timed
    one). Never raises."""
    try:
        if not isinstance(row, dict):
            return False
        if str(row.get("gate_id") or "").strip() != GATE_ID:
            return False
        if str(row.get("source") or "").strip().lower() != SOURCE:
            return False
        if str(row.get("lane") or "").strip().lower() != LANE:
            return False
        rd = _to_date(row.get("rec_date"))
        at = _stamp_et(row.get("suppressed_at"))
        if rd is None or at is None:
            return False
        return at.date() == rd and at.time() < CUTOFF_ET
    except Exception:
        return False


def collapse_sessions(rows) -> "dict[date, dict]":
    """{rec_date: the ONE fund row kept for that session}: the highest composite_score, ticker
    A->Z on ties. Only fund rows (never the marker) with a readable rec_date and ticker are
    considered; a missing composite ranks below any number. The caller filters with
    `keep_row` first. Never raises."""
    best: "dict[date, tuple]" = {}
    for r in (rows if isinstance(rows, (list, tuple)) else []):
        try:
            if not isinstance(r, dict) or is_marker(r):
                continue
            d = _to_date(r.get("rec_date"))
            tk = _ticker(r.get("ticker"))
            if d is None or not tk:
                continue
            comp = _num(r.get("composite_score"))
            key = (-(comp if comp is not None else -math.inf), tk)   # sorts: high composite, A->Z
            if d not in best or key < best[d][0]:
                best[d] = (key, r)
        except Exception:
            continue
    return {d: v[1] for d, v in sorted(best.items())}


def bull_marker_dates(rows) -> "set[date]":
    """The rec_dates of kept `__MARKET__` markers whose tone is "bull" (Grow's own 09:45 up-day
    read). The caller filters with `keep_row` first."""
    out: "set[date]" = set()
    for r in (rows if isinstance(rows, (list, tuple)) else []):
        try:
            if is_marker(r) and str(r.get("tone") or "").strip().lower() == TONE_BULL:
                d = _to_date(r.get("rec_date"))
                if d is not None:
                    out.add(d)
        except Exception:
            continue
    return out


def flat_session_counts(rows, kept: "dict[date, dict]") -> "dict[str, int]":
    """{"flat_sessions": flat-tone markers (a trend-clear flat session the cron ran), "flat_with_fund":
    how many of those sessions held a fund (a kept session)}. Reported, never in the verdict.
    The caller filters with `keep_row` first."""
    flat: "set[date]" = set()
    for r in (rows if isinstance(rows, (list, tuple)) else []):
        try:
            if is_marker(r) and str(r.get("tone") or "").strip().lower() == TONE_FLAT:
                d = _to_date(r.get("rec_date"))
                if d is not None:
                    flat.add(d)
        except Exception:
            continue
    kept_days = set(kept or {})
    return {"flat_sessions": len(flat), "flat_with_fund": len(flat & kept_days)}


# ── 2. sessions, comparison day, episodes ───────────────────────────────────
def nyse_sessions(start: date, end: date, holidays=None) -> "list[date]":
    """Ordered NYSE session dates in [start, end] (weekdays that are not holidays). `holidays` is
    an iterable of ISO date strings; default `constants.NYSE_HOLIDAYS`."""
    if holidays is None:
        from stock_analyzer.constants import NYSE_HOLIDAYS
        holidays = NYSE_HOLIDAYS
    hol = {str(h) for h in holidays}
    out: "list[date]" = []
    d = start
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in hol:
            out.append(d)
        d += timedelta(days=1)
    return out


def comparison_session(start: date, bull_marker_dates, sessions) -> "date | None":
    """The comparison session for a kept session `start`: the first LATER session in `sessions`
    (an ordered list of NYSE session dates) that is in `bull_marker_dates`, looking at most
    CAP_SESSIONS sessions ahead; if none, the CAP_SESSIONS-th session after `start`. None when
    `start` is not in `sessions` or `sessions` doesn't reach far enough to decide (the episode
    can't be compared yet)."""
    sess = list(sessions or [])
    bull = set(bull_marker_dates or ())
    try:
        i = sess.index(start)
    except ValueError:
        return None
    window = sess[i + 1: i + 1 + CAP_SESSIONS]
    for d in window:
        if d in bull:
            return d
    if len(window) < CAP_SESSIONS:
        return None
    return window[-1]


def build_episodes(kept: "dict[date, dict]", bull_marker_dates, sessions) -> "list[dict]":
    """Episodes from the collapsed kept sessions {rec_date: fund row}. Each is
    {"first_session", "ticker", "composite_score", "comparison" (date | None),
     "capped" (True when no bull marker was found and the CAP session is used), "members"
     (the kept sessions inside it, first one included)}. A kept session before the comparison
    session belongs to the open episode; the next kept session on or after it starts a new one.
    An episode with no determinable comparison absorbs every later kept session (all of them
    are later still, so none can mature)."""
    days = sorted(d for d in (kept or {}) if isinstance(d, date))
    out: "list[dict]" = []
    i = 0
    while i < len(days):
        s = days[i]
        row = kept[s]
        c = comparison_session(s, bull_marker_dates, sessions)
        members = [s]
        j = i + 1
        while j < len(days) and (c is None or days[j] < c):
            members.append(days[j])
            j += 1
        out.append({
            "first_session": s,
            "ticker": _ticker(row.get("ticker")),
            "composite_score": _num(row.get("composite_score")),
            "comparison": c,
            "capped": (c is not None and c not in set(bull_marker_dates or ())),
            "members": members,
        })
        i = j
    return out


def is_mature(first_session: date, last_close_date: date, sessions) -> bool:
    """True when `first_session` is at least MATURITY_SESSIONS NYSE sessions before the last
    available close (the number of sessions after `first_session` up to and including
    `last_close_date` is >= MATURITY_SESSIONS). Decided by date only, never by outcome."""
    if first_session is None or last_close_date is None:
        return False
    n = sum(1 for d in (sessions or []) if first_session < d <= last_close_date)
    return n >= MATURITY_SESSIONS


# ── 3. cost and verdict ─────────────────────────────────────────────────────
def waiting_cost(adj_first, adj_cmp) -> "float | None":
    """Waiting cost in PERCENT: Adj Close at the comparison session / Adj Close at the first
    session - 1. None when either price is missing, non-finite or not positive (an unpriceable
    episode is counted and listed, never imputed)."""
    a = _num(adj_first)
    b = _num(adj_cmp)
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return (b / a - 1.0) * 100.0


def episode_cost(adj_first, adj_cmp, *, grow_picked_same_day: bool = False) -> "float | None":
    """One episode's cost in percent. A fund Grow itself picked on the episode's first session
    cost nothing to wait for (0.0, kept in the sample); otherwise `waiting_cost`."""
    if grow_picked_same_day:
        return 0.0
    return waiting_cost(adj_first, adj_cmp)


def verdict(costs) -> "tuple[str, dict]":
    """(verdict text, stats) over the matured, priced episodes' costs (percent). N < MIN_EPISODES
    -> NOT_ENOUGH. N >= MIN_EPISODES AND mean >= MIN_MEAN_COST_PCT AND mean >= MIN_T x
    (sample sd / sqrt(N)) -> RELAX; otherwise KEEP. All comparisons inclusive. `stats` carries
    n, mean, sd, se, t, median, share_positive (percent) and the baseline, for the printout
    (median / share_positive never decide). Non-numeric entries are dropped and counted in
    n_unusable."""
    raw = list(costs or [])
    xs = [v for v in (_num(c) for c in raw) if v is not None]
    n = len(xs)
    stats: dict = {
        "n": n, "n_unusable": len(raw) - n,
        "mean": None, "sd": None, "se": None, "t": None,
        "median": None, "share_positive": None,
        "baseline_median_pct": NO_COST_BASELINE_MEDIAN_PCT,
        "baseline_share_positive_pct": NO_COST_BASELINE_SHARE_POSITIVE_PCT,
    }
    if n:
        stats["mean"] = sum(xs) / n
        stats["median"] = statistics.median(xs)
        stats["share_positive"] = 100.0 * sum(1 for v in xs if v > 0) / n
    if n >= 2:
        sd = statistics.stdev(xs)
        se = sd / math.sqrt(n)
        stats["sd"], stats["se"] = sd, se
        stats["t"] = (stats["mean"] / se) if se > 0 else None
    if n < MIN_EPISODES:
        return NOT_ENOUGH, stats
    mean, se = stats["mean"], stats["se"]
    if mean >= MIN_MEAN_COST_PCT and mean >= MIN_T * se:
        return RELAX, stats
    return KEEP, stats

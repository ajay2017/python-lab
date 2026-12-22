"""Entry-timing C0 readout: which `ENTRY_STRETCH_MAX_ATR` does the data pick?

READ-ONLY DIAGNOSTIC. Pure aggregation over the Enter Now base-rate export's row dicts
(`scripts/enter_now_regime_readout.py --csv`; values arrive as strings, "" = missing) and
over price frames the caller downloaded (scripts/entry_stretch_readout.py). No DB, no
network, no wiring: it changes no gate, recommendation or number the app shows.

PRE-REGISTERED 2026-12-21, BEFORE ANY STRETCH FIGURE WAS COMPUTED (owner Q1-Q3 "as
recommended", docs/plans/entry-timing.md "C0"). Never move these values after data is seen.

  * Population: one episode = the CSV's `episode_id`; its FIRST call (earliest rec_date)
    carries the episode's stretch, `alpha_30` and `alpha_10`. An empty alpha = not matured.
  * Price at the call: the call-day OPEN (the 09:45 ET email decides near the open). The
    prior close is a cross-check only and never feeds the pick.
  * Measure: `entry_stretch.stretch_atr` (SMA20 / ATR14 of the completed bars before the
    call day). Unreadable episodes are counted and sit in neither cell.
  * Candidates: 3.0 and 3.5 only (CANDIDATES). 2.5 is not considered.
  * Cells: stretch strictly above the candidate = "hold", otherwise "clear", judged with
    `enter_now_readout.go_live_check`'s floors (GATE_LEDGER_FIRM_CALLS episodes and
    GATE_LEDGER_MIN_TICKERS distinct tickers in EACH 30-session cell).
  * PICK RULE: 3.0 only if, at 3.0, both 30-session cells clear the floors AND the hold
    cell's beat-SPY share (alpha_30 > 0) is STRICTLY below the clear cell's. In every other
    case (not enough data, equal, or higher) 3.5.
  * Reported, never part of the pick: the 10-session cells and median alphas, the
    prior-close cross-check, the cost of waiting, the unread / missing-history counts and
    a single-regime caveat.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from statistics import median

import pandas as pd

from stock_analyzer import enter_now_readout as eno
from stock_analyzer import entry_stretch, held_stop

# Pre-registered 2026-12-21; never moved after data is seen.
CANDIDATES = (3.0, 3.5)
WAIT_HORIZON = 30          # sessions a held episode may wait before it "never came back"

_PICK_LOOSE = CANDIDATES[-1]
_PICK_TIGHT = CANDIDATES[0]
REASON_NOT_ENOUGH = "not enough data"
REASON_NOT_BELOW = "hold not below clear"


def field_name(candidate: float) -> str:
    """The row field `classify` writes for a candidate: 3.0 -> "stretch_3_0"."""
    return f"stretch_{float(candidate):.1f}".replace(".", "_")


def _iso(v) -> date | None:
    try:
        return datetime.strptime(str(v).strip()[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def first_calls(rows) -> list[dict]:
    """One row per `episode_id`: the one with the earliest rec_date (ties keep the row
    that came first). A row with no episode_id or an unparseable rec_date is skipped.
    Rows are copied; the input is not mutated. Ordered by rec_date, then episode_id."""
    best: dict[str, tuple[date, dict]] = {}
    for r in rows or []:
        ep = str(r.get("episode_id") or "").strip()
        d = _iso(r.get("rec_date"))
        if not ep or d is None:
            continue
        if ep not in best or d < best[ep][0]:
            best[ep] = (d, r)
    ordered = sorted(best.items(), key=lambda kv: (kv[1][0], kv[0]))
    return [dict(r) for _, (_, r) in ordered]


def classify(episodes, stretch_by_episode: dict, candidate: float) -> list[dict]:
    """Copies of `episodes` with `field_name(candidate)` set to "hold" / "clear" /
    "unread" (stretch missing from the map or None = unread), the field
    `enter_now_readout.go_live_check(rule_field=...)` reads. Alpha fields stay as they
    came (go_live_check's own float coercion reads CSV strings and "" = missing)."""
    f = field_name(candidate)
    out = []
    for r in episodes or []:
        t = dict(r)
        s = stretch_by_episode.get(str(r.get("episode_id") or "").strip())
        t[f] = entry_stretch.stretch_verdict(s, candidate)
        out.append(t)
    return out


# -- the pick -----------------------------------------------------------------

def pick_reason(res_at_3_0) -> str | None:
    """None when the pre-registered rule picks 3.0, else why it falls back to 3.5."""
    try:
        c1 = next(c for c in res_at_3_0["criteria"] if c["id"] == 1)
        if c1["status"] != eno.MET:
            return REASON_NOT_ENOUGH
        hold, pas = res_at_3_0["hold"]["beat_share"], res_at_3_0["pass"]["beat_share"]
        if hold is not None and pas is not None and hold < pas:
            return None
        return REASON_NOT_BELOW
    except Exception:
        return REASON_NOT_ENOUGH


def pick(res_at_3_0) -> float:
    """3.0 only if criterion 1 (the floors) is MET for the 30-session cells AND the hold
    beat-SPY share is strictly below the clear (pass) share; otherwise 3.5. Takes the
    `go_live_check` result at 3.0."""
    return _PICK_TIGHT if pick_reason(res_at_3_0) is None else _PICK_LOOSE


# -- the cost of waiting ------------------------------------------------------

def _all_bars(df):
    return held_stop.completed_bars(df, date(2100, 1, 1))


def wait_move(df, rec_date: date, candidate: float, horizon: int = WAIT_HORIZON) -> dict:
    """What waiting would have cost one held episode.

    From the call-day open, look at each later session (up to `horizon` of them) in turn:
    the first whose stretch, measured the same way as of that session with that
    session's OPEN as the price, is at or below `candidate` ends the wait. Returns
    {"status", "move_pct", "sessions"}:
      "came_back" move_pct = % move from the call-day open to that session's open;
      "never"     `horizon` later sessions were all still above the candidate;
      "pending"   the data ends before `horizon` later sessions (no verdict yet);
      "unread"    no usable call-day bar / open, or no frame.
    Never raises."""
    unread = {"status": "unread", "move_pct": None, "sessions": None}
    try:
        bars = _all_bars(df)
        ts = pd.Timestamp(rec_date)
        if ts not in bars.index:
            return unread
        call_open = float(bars.loc[ts, "Open"])
        if not (math.isfinite(call_open) and call_open > 0):
            return unread
        later = bars[bars.index > ts].head(horizon)
        for i, (d, row) in enumerate(later.iterrows(), start=1):
            s = entry_stretch.stretch_atr(df, d.date(), row["Open"])
            if s is not None and s <= candidate:
                return {"status": "came_back", "sessions": i,
                        "move_pct": (float(row["Open"]) / call_open - 1.0) * 100.0}
        return {"status": "never" if len(later) >= horizon else "pending",
                "move_pct": None, "sessions": None}
    except Exception:
        return unread


def wait_cost(items, candidate: float, horizon: int = WAIT_HORIZON) -> dict:
    """`wait_move` over held episodes. `items` = [(frame, rec_date), ...]. Returns
    {"moves": [% moves of the episodes that came back], "never": n, "pending": n,
    "unread": n}."""
    out = {"moves": [], "never": 0, "pending": 0, "unread": 0}
    for df, rec in items or []:
        w = wait_move(df, rec, candidate, horizon)
        if w["status"] == "came_back":
            out["moves"].append(w["move_pct"])
        else:
            out[w["status"]] += 1
    return out


# -- summary and report -------------------------------------------------------

def _count(rows, field) -> dict:
    out = {}
    for v in ("hold", "clear", "unread"):
        sel = [r for r in rows if r.get(field) == v]
        out[v] = len(sel)
        out[f"tickers_{v}"] = len({str(r.get("ticker") or "").strip().upper() for r in sel})
    return out


def summarise_candidate(rows, candidate: float, xcheck_rows=None, wait=None) -> dict:
    """Everything `format_report` shows for one candidate. `rows` = `classify` output at
    this candidate (open price); `xcheck_rows` = the same episodes classified with the
    prior close as the price (cross-check only); `wait` = `wait_cost` output."""
    f = field_name(candidate)
    out = {"candidate": candidate, "field": f, "counts": _count(rows, f),
           "res": eno.go_live_check(rows, rows, rule_field=f), "wait": wait}
    if xcheck_rows is not None:
        by_ep = {str(r.get("episode_id")): r.get(f) for r in xcheck_rows}
        out["xcheck"] = _count(xcheck_rows, f)
        out["xcheck_flips"] = sum(1 for r in rows
                                  if by_ep.get(str(r.get("episode_id"))) not in (None, r.get(f)))
    return out


def _cell_line(name: str, c: dict, indent: str = "    ") -> str:
    head = f"{indent}{name:<18} episodes {c['n']:<4} tickers {c['tickers']:<3}"
    if not c["figures_shown"]:
        return f"{head} below the floor, figures withheld"
    return (f"{head} beat SPY {c['beat_share'] * 100:5.1f}%   "
            f"median alpha {c['median_alpha']:+.2f} pp")


def _pct(x) -> str:
    return f"{x:+.2f}%"


def format_report(per_candidate: dict, meta: dict) -> list[str]:
    """Printable lines. `per_candidate` = {candidate: summarise_candidate(...)}; `meta` =
    {n_episodes, n_tickers, missing_episodes, missing_tickers, first_date, last_date}.
    Ends with the PICK line."""
    lines = [
        "ENTRY STRETCH READOUT (read-only, pre-registered 2026-12-21; docs/plans/entry-timing.md C0)",
        f"episodes {meta.get('n_episodes')} across {meta.get('n_tickers')} tickers; price at the "
        "call = the call-day open; stretch = (price - SMA20) / ATR14 over completed bars",
        f"missing history (ticker not downloaded, or no bar on the call day): "
        f"{meta.get('missing_episodes')} episodes, "
        f"{meta.get('missing_tickers')} tickers (counted as unread, in neither cell)",
        f"CAVEAT: sample {meta.get('first_date')}..{meta.get('last_date')}, one market regime",
    ]
    for cand in CANDIDATES:
        s = per_candidate.get(cand)
        if s is None:
            continue
        n, res = s["counts"], s["res"]
        lines += [
            "",
            f"CANDIDATE {cand:.1f} ATR (hold = stretch strictly above {cand:.1f})",
            f"  episodes: hold {n['hold']} ({n['tickers_hold']} tickers), clear {n['clear']} "
            f"({n['tickers_clear']} tickers), unread {n['unread']} ({n['tickers_unread']} tickers)",
            "  30-session cells (the pick reads these):",
            _cell_line("hold (30)", res["hold"]),
            _cell_line("clear (30)", res["pass"]),
            "  10-session cells (reported only):",
            _cell_line("hold (10)", res["hold_10"]),
            _cell_line("clear (10)", res["pass_10"]),
        ]
        x = s.get("xcheck")
        if x is not None:
            lines.append(
                f"  prior-close cross-check (not part of the pick): hold {x['hold']} "
                f"(vs {n['hold']} at the open), clear {x['clear']}, unread {x['unread']}; "
                f"{s.get('xcheck_flips', 0)} episodes change verdict")
        w = s.get("wait")
        if w is not None:
            med = _pct(median(w["moves"])) if w["moves"] else "-"
            lines.append(
                f"  wait cost (call-day open to the open of the first session back at or "
                f"below {cand:.1f}, within {WAIT_HORIZON} sessions): median move {med} over "
                f"{len(w['moves'])} episodes; never came back {w['never']}; data too short "
                f"{w['pending']}; unread {w['unread']}")
    s3 = per_candidate.get(_PICK_TIGHT)
    res3 = s3.get("res") if isinstance(s3, dict) else None   # missing -> pick() falls back to 3.5
    chosen, why = pick(res3), pick_reason(res3)
    tail = f"{chosen:.1f}" if why is None else f"{chosen:.1f} ({why})"
    lines += ["", f"ENTRY_STRETCH_MAX_ATR pick (pre-registered rule): {tail}"]
    return lines

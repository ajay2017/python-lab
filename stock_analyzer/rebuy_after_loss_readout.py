"""Re-buy-after-loss readout (entry-holds Batch A2-4, docs/plans/entry-holds-batch-a.md).

READ-ONLY DIAGNOSTIC. Nothing here is wired into the app, changes a decision or writes
to the DB. It answers one question the owner pre-registered (the "Pre-registration:
re-buy-after-loss hold criterion (Q7)" section of the plan, committed 2026-12-02 before
this readout existed): do journal BUYs made within `TAX_WASH_SALE_DAYS` of a loss sale
of the same name do worse than other buys, enough to justify designing a hold?

A PASS DOES NOT SWITCH ANYTHING ON. It licenses a design (planner, then the owner's
decision, then an Opus-reviewed build). The wash-sale note (`wash_sale_note`) is
awareness only and does not depend on this verdict.

Pre-registered, and implemented exactly (a change here is post-hoc):
  * Population: every journal BUY (not SPLIT), dated by the trade's own ET date.
  * Cells, disjoint, in this precedence: `rebuy_after_loss` -> `unknown_cost` ->
    `other_buy`. `rebuy_after_gain_only` (the window holds gain lots only) is an
    exploratory sub-cell of `other_buy`, never decisive.
  * The per-lot rule (loss / unknown_cost / gain) is `wash_sale_note.lot_kind`, the
    SAME rule the note uses; it is imported, never copied. A lot closed by a SELL with
    no price is unknown_cost, never a loss.
  * On the buy's own date a sale counts only if its `traded_at` is earlier than the
    buy's; when either row has no time of day (`trade_time.is_placeholder_time`) it
    counts and the pair is counted and printed.
  * Episodes: `enter_now_readout.group_episodes` (gap `EPISODE_GAP_SESSIONS`) run
    inside segments that are cut at every SELL of the ticker and at a `rebuy_after_loss`
    buy whose previous buy is not one (consecutive re-buys with no SELL between them
    group under the same gap). `group_episodes` is never edited, so rule A's episodes are
    unchanged. An episode takes its first buy's cell and is graded from that buy.
  * Outcome: alpha vs SPY, close to close, from the close of the first buy's date (the
    next NYSE session's close when that date is not a trading day), at
    `GATE_LEDGER_HORIZON_TRADING_DAYS` and `ENTRY_REGIME_GO_LIVE_EARLY_HORIZON`.
  * The four criteria are `enter_now_readout.go_live_check(..., rule_field="cell")`
    with "hold" = rebuy_after_loss and "clear" = other_buy, reused verbatim.
  * A verdict counts only at the pre-set reads (`COUNTED_READS`); the first counted
    read with criterion 1 met is the decision read; a pass needs one confirming read;
    a NOT MET with the floors met closes the question; below the floors the printer
    says NOT ENOUGH DATA, never NOT MET.

Pure: no streamlit, no network, no DB, no clock reads (`today` is passed in).
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import date, timedelta
from statistics import median

import pandas as pd

from stock_analyzer import enter_now_readout as eno
from stock_analyzer import tax_report, trade_time
from stock_analyzer.constants import (
    ENTRY_REGIME_GO_LIVE_EARLY_HORIZON,
    GATE_LEDGER_HORIZON_TRADING_DAYS,
    GATE_LEDGER_MIN_CALLS,
    TAX_WASH_SALE_DAYS,
)
from stock_analyzer.data import is_trading_day
from stock_analyzer.market_time import ET
from stock_analyzer.wash_sale_note import lot_kind

REBUY = "rebuy_after_loss"
UNKNOWN_COST = "unknown_cost"
OTHER = "other_buy"
# go_live_check's rule_field values: "hold" = the cell the hold would bind, "clear" = the
# comparison cell. unknown_cost is in neither (go_live_check counts it as "unknown").
_VERDICT_OF = {REBUY: "hold", OTHER: "clear", UNKNOWN_COST: UNKNOWN_COST}
CELL_ORDER = (REBUY, UNKNOWN_COST, OTHER)

# The pre-set reads at which a verdict counts (plan: the ~2027-02-15 strategic review, then
# each calendar quarter-end) and the sunset. Dates from the pre-registration, not decision
# thresholds; a change is a fresh pre-registration.
COUNTED_READS = (date(2027, 2, 15), date(2027, 3, 31), date(2027, 6, 30),
                 date(2027, 9, 30), date(2027, 12, 31))
SUNSET_READ = date(2027, 12, 31)

# Population events (dated footnotes; the criteria are unchanged). The A2-3 note's date is
# the day it was pushed (set 2026-12-02, expected that night; correct it if the push slipped).
POPULATION_EVENTS = (
    ("rule A went live (A1 82e7a30c)", date(2026, 11, 30)),
    ("the wash-sale note shipped (A2-3)", date(2026, 12, 2)),
)

NO_VERDICT_LINE = "no verdict (not the pre-registered population)"

# `--since` / a non-default gap are not the pre-registered population.
def population_ok(episode_gap: int, since) -> bool:
    """True only for every journal BUY (no `--since`) and the default episode gap."""
    return eno.go_live_population_ok(episode_gap, since)


# ── small helpers ────────────────────────────────────────────────────────────

def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def anchor_session(d: date) -> date:
    """The session whose close grades a buy: `d` when it is a trading day, else the next one."""
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def _norm_ticker(v) -> str:
    return str(v).strip().upper()


def _prepare(trades_df) -> tuple[pd.DataFrame, int]:
    """The journal as the ledger reads it: UTC `_ts`, ET `_day`, upper-case ticker / action,
    sorted by (`_ts`, `id`) (the ledger's own processing order). Returns (frame, number of
    rows dropped for an unparseable `traded_at`). The `ticker` column itself is normalised
    (stripped, upper-case) so the ledger groups by exactly the key the buys use."""
    df = trades_df.copy()
    if "id" not in df.columns:
        df["id"] = range(len(df))
    df["_ts"] = pd.to_datetime(df["traded_at"], errors="coerce", utc=True, format="ISO8601")
    n_before = len(df)
    df = df.dropna(subset=["_ts"])
    dropped = n_before - len(df)
    df["ticker"] = df["ticker"].map(_norm_ticker)
    df["_tk"] = df["ticker"]
    df["_act"] = df["action"].astype(str).str.upper()
    df["_day"] = [t.tz_convert(ET).date() for t in df["_ts"]]
    return df.sort_values(["_ts", "id"], ascending=True).reset_index(drop=True), dropped


def _no_time(row) -> bool:
    """A row with no real time of day (an import anchor or an app-invented time)."""
    return trade_time.is_placeholder_time(row.get("traded_at"), row.get("traded_at_time_known"))


def _ledger_lots(df: pd.DataFrame, today: date) -> list[dict]:
    """Every closed FIFO lot of the journal, each tagged `kind` (`lot_kind`) and `loss`."""
    if df.empty:
        return []
    years = range(min(df["_day"]).year, max(df["_day"]).year + 1)
    out: list[dict] = []
    for y in years:
        led = tax_report.build_realized_lot_ledger(df, y, today=today)
        for r in led["rows"]:
            k = lot_kind(r)
            out.append({"ticker": _norm_ticker(r["ticker"]), "sell_date": r["sell_date"],
                        "buy_date": r.get("buy_date"), "shares": float(r.get("shares") or 0.0),
                        "gain": r.get("gain"), "kind": k,
                        "loss": -float(r["gain"]) if k == "loss" else None})
    return out


def _sell_attribution(df: pd.DataFrame, ticker: str, day: date, today: date) -> list[dict]:
    """For each SELL of `ticker` dated `day` (ET): its timestamp, whether it has no time
    of day, and the kind of every lot it closed. The ledger doesn't say which SELL closed
    a lot, so a sell's lots are the ledger rows it ADDS: the year's rows for the journal
    up to and including it, minus the rows for the journal up to just before it."""
    own = df[df["_tk"] == ticker].reset_index(drop=True)

    def year_rows(sub) -> list[dict]:
        if sub.empty:
            return []
        return tax_report.build_realized_lot_ledger(sub, day.year, today=today)["rows"]

    out = []
    for pos in range(len(own)):
        r = own.iloc[pos]
        if "SELL" not in r["_act"] or "SPLIT" in r["_act"] or r["_day"] != day:
            continue
        before = year_rows(own.iloc[:pos])
        after = year_rows(own.iloc[:pos + 1])
        added = after[len(before):]
        out.append({"ts": r["_ts"], "no_time": _no_time(r), "kinds": [lot_kind(x) for x in added],
                    "losses": [-float(x["gain"]) for x in added if lot_kind(x) == "loss"]})
    return out


# ── cells ────────────────────────────────────────────────────────────────────

def classify_buys(trades_df, *, today: date) -> dict:
    """Every journal BUY with its cell.

    Returns {"buys": [...], "df": the prepared journal, "lots": closed lots,
    "same_day_pairs": int, "unparseable_dropped": rows left out for an unparseable
    `traded_at`, "after_as_of_dropped": rows dated after `today`}. `today` is the AS-OF date:
    a row dated after it (ET) is left out, so a late run of a counted read reproduces the
    read as of its checkpoint. `None` trades -> None (unreadable is never "no buys").
    Each buy: ticker, rec_date / buy_date (the trade's ET date), anchor_date, ts, no_time,
    price, shares, id, trigger_type, cell_name (REBUY / UNKNOWN_COST / OTHER), cell
    ("hold" / "unknown_cost" / "clear"), gain_only, loss_dollars (the deferred-loss
    ceiling: the counted loss lots' dollars), days_since (the most recent counted loss
    sale), is_add (the name was open just before this buy), pos (journal order).
    """
    if trades_df is None:
        return None
    if trades_df.empty or "action" not in trades_df.columns or "traded_at" not in trades_df.columns:
        return {"buys": [], "df": pd.DataFrame(), "lots": [], "same_day_pairs": 0,
                "unparseable_dropped": 0, "after_as_of_dropped": 0}
    df, unparseable = _prepare(trades_df)
    n_all = len(df)
    df = df[df["_day"] <= today].reset_index(drop=True)
    after = n_all - len(df)
    lots = _ledger_lots(df, today)
    lots_by_tk: dict[str, list[dict]] = {}
    for lot in lots:
        lots_by_tk.setdefault(lot["ticker"], []).append(lot)

    held: dict[str, float] = {}
    attr_cache: dict[tuple, list[dict]] = {}
    buys: list[dict] = []
    pairs = 0
    for pos, r in df.iterrows():
        tk, act = r["_tk"], r["_act"]
        sh = _f(r.get("shares"))
        if not tk or sh is None or sh <= 0:
            continue
        before = held.get(tk, 0.0)
        if "SPLIT" in act:
            held[tk] = sh
            continue
        if "SELL" in act:
            held[tk] = max(0.0, before - sh)
            continue
        if "BUY" not in act:
            continue
        held[tk] = before + sh
        d = r["_day"]
        start = d - timedelta(days=TAX_WASH_SALE_DAYS)
        buy_no_time = _no_time(r)
        counted: list[dict] = []
        for lot in lots_by_tk.get(tk, []):
            sd = lot["sell_date"]
            if sd < start or sd > d:
                continue
            if sd < d:
                counted.append(lot)
        # Lots closed on the buy's own date: attribute them to their SELL and apply the
        # same-day ordering rule.
        if any(lot["sell_date"] == d for lot in lots_by_tk.get(tk, [])):
            key = (tk, d)
            if key not in attr_cache:
                attr_cache[key] = _sell_attribution(df, tk, d, today)
            for s in attr_cache[key]:
                no_time = buy_no_time or s["no_time"]
                if no_time and "loss" in s["kinds"]:
                    pairs += 1          # one pair per (buy, loss SELL), however many lots it closed
                if no_time or s["ts"] < r["_ts"]:
                    for k, loss in zip(s["kinds"], _loss_iter(s)):
                        counted.append({"kind": k, "loss": loss, "sell_date": d})
        kinds = [c["kind"] for c in counted]
        losses = [c for c in counted if c["kind"] == "loss"]
        if losses:
            cell = REBUY
        elif "unknown_cost" in kinds:
            cell = UNKNOWN_COST
        else:
            cell = OTHER
        price = _f(r.get("price"))
        buys.append({
            "ticker": tk, "rec_date": d, "buy_date": d, "anchor_date": anchor_session(d),
            "ts": r["_ts"], "no_time": buy_no_time, "id": r.get("id"), "pos": int(pos),
            "price": price if price and price > 0 else None, "shares": sh,
            "trigger_type": r.get("trigger_type"),
            "cell_name": cell, "cell": _VERDICT_OF[cell],
            "gain_only": cell == OTHER and "gain" in kinds,
            "loss_dollars": sum(c["loss"] or 0.0 for c in losses),
            "days_since": min((d - c["sell_date"]).days for c in losses) if losses else None,
            "is_add": before > 1e-6,
        })
    return {"buys": buys, "df": df, "lots": lots, "same_day_pairs": pairs,
            "unparseable_dropped": unparseable, "after_as_of_dropped": after}


def integrity_lines(cls: dict) -> list[str]:
    """Population-integrity line: journal rows the readout could not use."""
    return [f"journal rows left out: {cls['unparseable_dropped']} with an unparseable traded_at, "
            f"{cls['after_as_of_dropped']} dated after the as-of date"]


def _loss_iter(s: dict):
    """The loss dollars of a sell's lots, aligned with `kinds` (None for non-loss lots)."""
    it = iter(s["losses"])
    for k in s["kinds"]:
        yield next(it) if k == "loss" else None


# ── episodes ─────────────────────────────────────────────────────────────────

def build_episodes(buys: list[dict], df: pd.DataFrame,
                   gap: int = eno.EPISODE_GAP_SESSIONS) -> list[dict]:
    """Episodes over `buys`: each ticker's buys are cut into segments at every SELL of the
    ticker between two buys and at a `rebuy_after_loss` buy whose previous buy in the
    segment is NOT a `rebuy_after_loss` (so consecutive re-buys with no SELL between them
    stay in one segment), then `enter_now_readout.group_episodes` runs inside each segment
    under the same session gap. An episode takes its first buy's cell. Returns the
    episodes (group_episodes' shape); `ep["first"]` is the first buy's dict."""
    sells_by_tk: dict[str, list[int]] = {}
    if len(df):
        for pos, r in df.iterrows():
            if "SELL" in r["_act"] and "SPLIT" not in r["_act"]:
                sells_by_tk.setdefault(r["_tk"], []).append(int(pos))
    by_tk: dict[str, list[dict]] = {}
    for b in sorted(buys, key=lambda x: x["pos"]):
        by_tk.setdefault(b["ticker"], []).append(b)
    eps: list[dict] = []
    for tk, bs in by_tk.items():
        sells = sells_by_tk.get(tk, [])
        segs: list[list[dict]] = []
        prev = None
        for b in bs:
            new = (prev is None
                   or any(prev["pos"] < s < b["pos"] for s in sells)
                   or (b["cell_name"] == REBUY and prev["cell_name"] != REBUY))
            if new:
                segs.append([])
            segs[-1].append(b)
            prev = b
        for seg in segs:
            eps.extend(eno.group_episodes(seg, gap))
    eps.sort(key=lambda e: (e["first_date"], e["ticker"]))
    return eps


def episode_rows(episodes: list[dict]) -> list[dict]:
    """Each episode's FIRST buy (the row graded), tagged with its episode size."""
    out = []
    for ep in episodes:
        ep["first"]["n_buys_in_episode"] = ep["n_calls"]
        ep["first"]["episode_buy_dates"] = sorted({c["buy_date"] for c in ep["calls"]})
        out.append(ep["first"])
    return out


# ── the pre-registered check ────────────────────────────────────────────────

def go_live(rows_30: list[dict], rows_10: list[dict]) -> dict:
    """The four pre-registered criteria, through `enter_now_readout.go_live_check`
    unchanged (`rule_field="cell"`: "hold" = rebuy_after_loss, "clear" = other_buy)."""
    return eno.go_live_check(rows_30, rows_10, rule_field="cell")


def next_counted_read(today: date) -> date | None:
    """The first counted read on or after `today` (None after the sunset)."""
    return next((d for d in COUNTED_READS if d >= today), None)


def is_counted_read(d: date) -> bool:
    """True when `d` is one of the pre-set checkpoint dates (`COUNTED_READS`)."""
    return d in COUNTED_READS


def validate_counted_read(counted_read: date | None, today: date, confirming: bool) -> str | None:
    """An error message for a bad `--counted-read` / `--confirming-read` combination, else None.

    A counted read is requested for a pre-set checkpoint, and the run is evaluated AS OF
    that checkpoint (see `assemble`), so a late run reproduces it. The date must be listed
    in `COUNTED_READS` and not in the future (a checkpoint that has not happened has no
    data). `--confirming-read` needs a counted read dated after the first checkpoint (the
    decision read is the earliest one)."""
    if confirming and counted_read is None:
        return "--confirming-read needs --counted-read YYYY-MM-DD (the confirming read's checkpoint)."
    if counted_read is None:
        return None
    listed = ", ".join(str(d) for d in COUNTED_READS)
    if counted_read not in COUNTED_READS:
        return (f"--counted-read {counted_read} is not a pre-set counted read; the checkpoints "
                f"are: {listed}.")
    if counted_read > today:
        return (f"--counted-read {counted_read} is in the future (today is {today}); a "
                "checkpoint can only be read on or after its date.")
    if confirming and counted_read <= COUNTED_READS[0]:
        return (f"--confirming-read: {counted_read} is not after the first counted read "
                f"({COUNTED_READS[0]}), which is the decision read, so it cannot be the "
                "confirming read.")
    return None


COUNTS_ONLY_IF_LINE = (
    'This read counts only if it is listed under CLAUDE.md "Dated gates" and the question is '
    "still open (no earlier counted NOT MET; not past the 2027-12-31 sunset). The script can't "
    "check either.")


def header_lines(today: date, *, since=None, gap: int = eno.EPISODE_GAP_SESSIONS,
                 counted_read: date | None = None) -> list[str]:
    """The header. `counted_read` is the checkpoint the run was asked to read (None = an
    informational run, whatever today's date)."""
    nxt = next_counted_read(today)
    lines = [
        f"Re-buy-after-loss readout (read-only), run {today}",
        "Pre-registered in docs/plans/entry-holds-batch-a.md (Q7, committed 2026-12-02, "
        "amended the same day before any run). A pass wires NOTHING: it only licenses a design.",
        "Next counted read: ~2027-02-15 (the strategic review), then each calendar quarter-end "
        f"to {SUNSET_READ}. A verdict counts only when the run is asked for one of those "
        "checkpoints (--counted-read); any other run is informational and counts for nothing."
        + (f" Next checkpoint on or after today: {nxt}." if nxt else
           " No checkpoint is left (the question has sunset)."),
    ]
    if counted_read is not None:
        lines.append(f"COUNTED READ for the {counted_read} checkpoint, evaluated AS OF that date: "
                     "buys dated after it are left out and maturity is judged at it, so a late "
                     "run reproduces the read.")
        lines.append(COUNTS_ONLY_IF_LINE)
    else:
        lines.append("INFORMATIONAL run (no --counted-read): nothing printed below counts, even "
                     "on a checkpoint date.")
    if not population_ok(gap, since):
        lines.append(f"Population: NOT the pre-registered one (--since={since or '-'}, "
                     f"episode gap {gap}); figures only, {NO_VERDICT_LINE}.")
    return lines


def _cell_line(name: str, c: dict, indent: str = "  ") -> str:
    head = f"{indent}{name:<22} episodes {c['n']:<4} tickers {c['tickers']:<3}"
    if not c["figures_shown"]:
        return f"{head} below the floor, figures withheld"
    return (f"{head} beat SPY {c['beat_share'] * 100:5.1f}%   "
            f"median alpha {c['median_alpha']:+.2f} pp")


def check_lines(res: dict, *, show_criteria: bool = True) -> list[str]:
    """The decisive block. Below the floors, or for a population that is not the
    pre-registered one (`show_criteria` False), only the cells print, never a criterion
    status (a status line there could read as a NOT MET that closes the question)."""
    lines = [
        f"DECISIVE CELLS, per episode, graded from each episode's first buy "
        f"({GATE_LEDGER_HORIZON_TRADING_DAYS}-session alpha vs SPY, close to close)",
        _cell_line("re-buy after loss", res["hold"]),
        _cell_line("other buy", res["pass"]),
        f"  (episodes in the unknown-cost cell, left out of both: {res['unknown_30']})",
        f"  {ENTRY_REGIME_GO_LIVE_EARLY_HORIZON}-session read (criterion 4):",
        _cell_line("re-buy after loss (10)", res["hold_10"], "    "),
        _cell_line("other buy (10)", res["pass_10"], "    "),
    ]
    if not show_criteria:
        lines.append("  criteria not judged: not the pre-registered population")
        return lines
    if not res["data_sufficient"]:
        lines.append("  criteria not judged: a cell is below its episode / ticker floor")
        return lines
    for c in res["criteria"]:
        extra = ""
        if c["id"] == 2 and c.get("gap_pp") is not None:
            extra = f" (gap {c['gap_pp']:+.1f} pp, needs >= {res['margin_pp']:g})"
        if c["id"] == 4 and c.get("diff10_pp") is not None:
            extra = f" (re-buy {'below' if c['diff10_pp'] < 0 else 'not below'} other)"
        lines.append(f"  ({c['id']}) {c['text']}: {c['status']}{extra}")
    return lines


def verdict_lines(res: dict, *, population_ok: bool, counted_read: bool,
                  confirming: bool = False, today: date | None = None) -> list[str]:
    """The verdict line(s) under the pre-registered stopping rule.

    No verdict for any other population. Below the floors it is NOT ENOUGH DATA (branch on
    `data_sufficient`, never on `overall`, which reads NOT MET on thin data). With the
    floors met: ALL MET at the decision read is "pass, needs the confirming read"; at the
    confirming read it is confirmed; any NOT MET closes the question. Off a counted read
    every outcome is informational. `confirming` says this is the confirming read."""
    if not population_ok:
        return [f"VERDICT: {NO_VERDICT_LINE}"]
    info = "" if counted_read else (
        " INFORMATIONAL: no --counted-read was given, so this counts for nothing.")
    sunset = counted_read and today is not None and today >= SUNSET_READ
    if not res["data_sufficient"]:
        if res["criteria"][0]["status"] == eno.MET:
            # criterion 1 is met (the decision read) but criterion 4's 10-session floors are
            # not: neither a verdict nor a closing is the script's to call.
            out = ["VERDICT: Criterion 1 is met, so this is the decision read, but criterion 4's "
                   "10-session floors are unmet: owner call before anything closes or passes."
                   + info]
            if sunset:
                out.append(f"This is the sunset read ({SUNSET_READ}): the question closes at the "
                           "sunset, with no further counted reads (owner call on the "
                           "criterion-4 gap).")
            return out
        out = ["VERDICT: NOT ENOUGH DATA. No hold, no pass." + info]
        if sunset:
            out.append("The floors are still unmet at the sunset read "
                       f"({SUNSET_READ}): the question closes as 'not enough data' (no hold).")
        return out
    if res["overall"] == "ALL MET":
        if confirming:
            return ["VERDICT: ALL FOUR MET again at the confirming read. The pass is confirmed: "
                    "it licenses DESIGNING a re-buy hold (planner, then the owner's decision, "
                    "then an Opus-reviewed build). It switches nothing on." + info]
        return ["VERDICT: ALL FOUR MET. Pass, needs the confirming read: all four MET again "
                "on the cumulative sample at the next counted read, before it licenses a "
                "design. It switches nothing on." + info]
    failed = ", ".join(str(c["id"]) for c in res["criteria"] if c["status"] != eno.MET)
    close = ("The floors are met, so this closes the question: no hold, no further counted "
             "reads; reopening it needs a fresh pre-registration with its own wait."
             if not confirming else
             "The earlier pass is not confirmed, so this closes the question: no hold, no "
             "further counted reads; reopening it needs a fresh pre-registration.")
    if counted_read:
        return [f"VERDICT: NOT MET (criteria {failed}). {close}"]
    return [f"VERDICT: NOT MET (criteria {failed}). Not a counted read: on a counted read "
            f"this would close the question.{info}"]


def verdict_for(res: dict, *, episode_gap: int, since, counted_read: date | None,
                confirming: bool = False) -> list[str]:
    """The verdict lines for a run: the population check (`--since`, a non-default gap) and
    the counted-read state (`counted_read` is the checkpoint, None = informational) decide
    the wording; the checkpoint is also the as-of date for the sunset test."""
    return verdict_lines(res, population_ok=population_ok(episode_gap, since),
                         counted_read=counted_read is not None, confirming=confirming,
                         today=counted_read)


# -- assembling the graded rows (the verdict-moving steps, out of the script) -

HORIZONS = (GATE_LEDGER_HORIZON_TRADING_DAYS, ENTRY_REGIME_GO_LIVE_EARLY_HORIZON)


def select_buys(buys: list[dict], *, as_of: date, since: date | None = None) -> list[dict]:
    """The buys in play: dated on or before the as-of checkpoint and, for a non-pre-registered
    `--since` run, on or after `since`."""
    return [b for b in buys if b["buy_date"] <= as_of
            and (since is None or b["buy_date"] >= since)]


def grade_rows(rows: list[dict], grade_fn, *, as_of: date) -> list[dict]:
    """Grade each episode's first buy at every horizon, as of `as_of`.

    `grade_fn(call, horizon, as_of) -> (status, alpha, ret)` is injected (the script wraps
    `enter_now_readout.grade_call` / `grade_return`, so maturity is judged at `as_of` before
    any price is fetched). The call carries `rec_date` = the ANCHOR session (the buy's date,
    or the next session if that is not a trading day: both legs run close to close from
    its close) and `price_at_surface` = the buy price. Sets `alpha_<h>`, `status_<h>`,
    `ret_<h>` on each row."""
    for r in rows:
        call = {"ticker": r["ticker"], "rec_date": r["anchor_date"],
                "price_at_surface": r["price"]}
        for h in HORIZONS:
            status, alpha, ret = grade_fn(call, h, as_of)
            r[f"alpha_{h}"], r[f"status_{h}"], r[f"ret_{h}"] = alpha, status, ret
    return rows


def assemble(cls: dict, grade_fn, *, as_of: date, since: date | None = None,
             gap: int = eno.EPISODE_GAP_SESSIONS) -> dict:
    """Buys -> episodes -> graded first-buy rows -> the pre-registered check, as of `as_of`.

    Returns {"buys", "episodes", "rows", "res"} (`res` is `go_live(rows, rows)`)."""
    buys = select_buys(cls["buys"], as_of=as_of, since=since)
    episodes = build_episodes(buys, cls["df"], gap)
    rows = grade_rows(episode_rows(episodes), grade_fn, as_of=as_of)
    return {"buys": buys, "episodes": episodes, "rows": rows, "res": go_live(rows, rows)}


# ── exploratory lines (reported alongside, never decisive) ──────────────────

def _beat(vals: list[float]) -> str:
    if not vals:
        return "-"
    return f"{sum(1 for v in vals if v > 0) / len(vals) * 100:.0f}%"


def cell_count_lines(buys: list[dict], rows: list[dict], same_day_pairs: int) -> list[str]:
    """Counts per cell (buys and episodes), the exploratory sub-cell and the same-day pairs."""
    n_b = Counter(b["cell_name"] for b in buys)
    n_e = Counter(r["cell_name"] for r in rows)
    lines = [f"CELLS (exploratory counts): {len(buys)} journal buys, {len(rows)} episodes"]
    for c in CELL_ORDER:
        lines.append(f"  {c:<22} buys {n_b.get(c, 0):<4} episodes {n_e.get(c, 0)}")
    lines.append(f"  rebuy_after_gain_only (sub-cell of other_buy, window holds gain lots only): "
                 f"buys {sum(1 for b in buys if b['gain_only'])}, episodes "
                 f"{sum(1 for r in rows if r['gain_only'])}")
    lines.append(f"  same-day pairs (a loss sale on the buy's own date, counted because either "
                 f"row has no time of day): {same_day_pairs}")
    return lines


def deferred_loss_lines(rows: list[dict]) -> list[str]:
    """Deferred-loss $ per cell: the loss lots in each episode's first buy's window."""
    lines = ["DEFERRED LOSS per cell (exploratory; the ceiling a re-buy would move into the new "
             "shares' basis; a loss lot is counted once per episode whose first buy it precedes)"]
    for c in CELL_ORDER:
        tot = sum(r["loss_dollars"] for r in rows if r["cell_name"] == c)
        lines.append(f"  {c:<22} ${tot:,.2f}")
    return lines


def concentration_lines(rows: list[dict]) -> list[str]:
    """Distinct calendar months and the largest single ticker's share, per cell."""
    lines = ["CONCENTRATION per cell (exploratory)"]
    for c in CELL_ORDER:
        rs = [r for r in rows if r["cell_name"] == c]
        if not rs:
            lines.append(f"  {c:<22} no episodes")
            continue
        months = {(r["buy_date"].year, r["buy_date"].month) for r in rs}
        top, n_top = Counter(r["ticker"] for r in rs).most_common(1)[0]
        lines.append(f"  {c:<22} {len(months)} calendar month(s); largest ticker {top} "
                     f"{n_top}/{len(rs)} = {n_top / len(rs) * 100:.0f}% of the episodes")
    return lines


def top_ticker_dropped_lines(rows_30: list[dict], rows_10: list[dict]) -> list[str]:
    """Criterion 2's gap with the most frequent ticker dropped from rebuy_after_loss."""
    rb = [r for r in rows_30 if r["cell_name"] == REBUY]
    if not rb:
        return ["CRITERION 2 without the most frequent re-buy ticker: no re-buy episodes"]
    top = Counter(r["ticker"] for r in rb).most_common(1)[0][0]
    keep30 = [r for r in rows_30 if not (r["cell_name"] == REBUY and r["ticker"] == top)]
    keep10 = [r for r in rows_10 if not (r["cell_name"] == REBUY and r["ticker"] == top)]
    res = go_live(keep30, keep10)
    gap = res["criteria"][1].get("gap_pp")
    base = go_live(rows_30, rows_10)["criteria"][1].get("gap_pp")
    f = lambda g: "withheld (below the floors)" if g is None else f"{g:+.1f} pp"   # noqa: E731
    return [f"CRITERION 2 without {top} (the most frequent re-buy ticker, exploratory): gap "
            f"{f(gap)}; with it {f(base)}"]


def split_lines(title: str, rows: list[dict], key, alpha_field: str, order=None) -> list[str]:
    """One exploratory split: for each value of `key(row)` and each decisive cell, N and the
    beat-SPY share / median (cells below `GATE_LEDGER_MIN_CALLS` read "building")."""
    vals: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        a = _f(r.get(alpha_field))
        if a is None or r["cell"] not in ("hold", "clear"):
            continue
        k = key(r)
        k = "unknown" if k is None else str(k)
        vals.setdefault(k, {"hold": [], "clear": []})[r["cell"]].append(a)
    lines = [title]
    keys = [k for k in (order or ()) if k in vals] + sorted(k for k in vals if k not in (order or ()))
    if not keys:
        return lines + ["  (no graded episodes)"]
    for k in keys:
        parts = []
        for cell, label in (("hold", "re-buy"), ("clear", "other")):
            v = vals[k][cell]
            if len(v) < GATE_LEDGER_MIN_CALLS:
                parts.append(f"{label} N={len(v)} building")
            else:
                parts.append(f"{label} N={len(v)} beat {_beat(v)} median {median(v):+.2f}")
        lines.append(f"  {k:<14} " + "   ".join(parts))
    return lines


def days_since_lines(rows: list[dict], alpha_field: str) -> list[str]:
    """Re-buy episodes by days since the loss sale: 0-10 vs 11-30 (exploratory)."""
    from stock_analyzer.constants import ADD_WINNER_COOLDOWN_DAYS as cut
    rb = [r for r in rows if r["cell_name"] == REBUY]
    lines = [f"RE-BUY EPISODES by days since the loss sale (exploratory; split at {cut})"]
    for label, pick in ((f"0-{cut}", lambda r: r["days_since"] <= cut),
                        (f"{cut + 1}-{TAX_WASH_SALE_DAYS}", lambda r: r["days_since"] > cut)):
        v = [a for a in (_f(r.get(alpha_field)) for r in rb if r["days_since"] is not None
                         and pick(r)) if a is not None]
        lines.append(f"  {label:<8} N={len(v)}" + ("" if len(v) < GATE_LEDGER_MIN_CALLS else
                                                    f" beat {_beat(v)} median {median(v):+.2f}"))
    return lines


def missed_winners_lines(rows: list[dict], alpha_field: str) -> list[str]:
    """The re-buy episodes that beat SPY: the winners a hold would have missed."""
    rb = [r for r in rows if r["cell_name"] == REBUY and _f(r.get(alpha_field)) is not None]
    win = [r for r in rb if _f(r[alpha_field]) > 0]
    top = sorted(win, key=lambda r: -_f(r[alpha_field]))[:5]
    lines = [f"WINNERS A HOLD WOULD HAVE MISSED (exploratory): {len(win)} of {len(rb)} graded "
             "re-buy episodes beat SPY"]
    for r in top:
        lines.append(f"  {r['ticker']:<6} {r['buy_date']}  alpha {_f(r[alpha_field]):+.2f} pp")
    return lines


def realized_pnl_lines(rows: list[dict], lots: list[dict]) -> list[str]:
    """Realized P&L of the CLOSED lots each cell's episodes opened (matched by ticker and
    the episode's buy dates; open lots are not counted; an approximation)."""
    lines = ["REALIZED P&L of the closed lots each episode opened (exploratory; matched by "
             "ticker + buy date, open lots not counted)"]
    for c in CELL_ORDER:
        tot, n = 0.0, 0
        for r in rows:
            if r["cell_name"] != c:
                continue
            extra = r.get("episode_buy_dates")
            dates = {r["buy_date"]} | set([] if extra is None else extra)
            for lot in lots:
                if lot["ticker"] == r["ticker"] and lot["buy_date"] in dates \
                        and lot["gain"] is not None and lot["kind"] != UNKNOWN_COST:
                    tot += float(lot["gain"])
                    n += 1
        lines.append(f"  {c:<22} {n} closed lot(s), ${tot:+,.2f}")
    return lines


def unpriceable_lines(rows: list[dict], alpha_field: str) -> list[str]:
    """Episodes with no alpha at the headline horizon, per cell: matured-or-not is the
    caller's (`matured_field`); here an episode with `alpha` None is simply not graded."""
    lines = ["EPISODES NOT GRADED at the headline horizon per cell (not matured yet, or unpriceable)"]
    for c in CELL_ORDER:
        rs = [r for r in rows if r["cell_name"] == c]
        un = [r for r in rs if r.get(alpha_field) is None]
        unp = [r for r in un if r.get("status_30") == "unpriced"]
        lines.append(f"  {c:<22} {len(un)} of {len(rs)} (unpriceable among them: {len(unp)})")
    return lines


def event_split_lines(rows: list[dict], alpha_field: str) -> list[str]:
    """The decisive cells split at each dated population event."""
    lines = ["FIGURES SPLIT AT THE POPULATION EVENTS (exploratory; the criteria are unchanged)"]
    for label, when in POPULATION_EVENTS:
        if when is None:
            lines.append(f"  {label}: date not recorded yet (added when pushed); no split")
            continue
        lines.append(f"  {label} ({when}):")
        for part, pick in (("buys before", lambda r: r["buy_date"] < when),
                           ("buys from", lambda r: r["buy_date"] >= when)):
            lines.append(f"    {part} that date:")
            lines += ["    " + ln for ln in split_lines(
                "", [r for r in rows if pick(r)], lambda r: "all", alpha_field)[1:]]
    return lines


def exploratory_lines(buys: list[dict], rows_30: list[dict], rows_10: list[dict],
                      lots: list[dict], same_day_pairs: int) -> list[str]:
    """Everything pre-registered as 'reported alongside' that the journal and the graded
    rows can show. Rows may carry optional `rule_a`, `asset_type`, `ret_30` (the script
    attaches them); a split on a missing field reads "unknown"."""
    a30 = f"alpha_{GATE_LEDGER_HORIZON_TRADING_DAYS}"
    out = ["", "EXPLORATORY, pre-registered as reported alongside; none of it is decisive"]
    out += cell_count_lines(buys, rows_30, same_day_pairs) + [""]
    out += deferred_loss_lines(rows_30) + [""]
    out += concentration_lines(rows_30) + [""]
    out += top_ticker_dropped_lines(rows_30, rows_10) + [""]
    for title, key, order in (
            ("SPLIT by rule A's verdict at the buy date (entry_regime)", lambda r: r.get("rule_a"),
             ("hold", "clear", "unknown")),
            ("SPLIT by trigger type (app-prompted vs self-initiated)",
             lambda r: r.get("trigger_type") or "unknown", None),
            ("SPLIT by stock vs ETF", lambda r: r.get("asset_type"), ("stock", "etf", "unknown")),
            ("SPLIT by new position vs add", lambda r: "add" if r.get("is_add") else "new", None)):
        out += split_lines(title, rows_30, key, a30, order) + [""]
    out += days_since_lines(rows_30, a30) + [""]
    out += missed_winners_lines(rows_30, a30) + [""]
    ret = [r for r in rows_30 if _f(r.get("ret_30")) is not None]
    if ret:
        out.append("ABSOLUTE 30-session return (the stock's own, exploratory), mean per cell")
        for c in CELL_ORDER:
            v = [_f(r["ret_30"]) for r in ret if r["cell_name"] == c]
            out.append(f"  {c:<22} N={len(v)}" + (f" mean {sum(v) / len(v):+.2f}%" if v else ""))
        out.append("")
    out += realized_pnl_lines(rows_30, lots) + [""]
    out += unpriceable_lines(rows_30, a30) + [""]
    out += event_split_lines(rows_30, a30)
    return out

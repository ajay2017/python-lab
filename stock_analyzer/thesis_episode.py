"""Which thesis belongs to a HELD name's CURRENT holding episode (N1 C2,
ThesisRebuyOldThesis; owner decision RA-4 = option A, 2026-12-18).

The bug: a name bought back after a full exit was reviewed against the OLD
position's thesis (the Sunday thesis lane and the AI Insights page took the
latest BUY with a non-blank thesis from ALL history). Live case: NVDA bought
11-09 with a thesis, fully sold 11-12, re-bought 12-02..12-07 with none; the
re-bought position was reviewed against the 11-09 thesis, dated 11-09.

The rule (option A): only BUYs of the current episode (since the last full exit)
count. A held name whose current episode has no thesis has NO thesis for the
review; the caller names the old one ("the last one was written for the 11-09
buy, closed 11-12") so the owner can write a fresh one.

Pure: no Streamlit, no DB. The episode start is `held_stop.episode_from_journal`
(the one journal replay in the app); this module only picks a BUY row inside it.

Known edge (documented, not solved): the episode start is a DATE (ET), so a full
exit and a re-buy on the same ET day put that day's earlier thesis BUY inside the
new episode.

Fail closed: when the episode start can't be found (journal unreadable, no open
position in the journal, holdings shares unreadable), NO thesis is used and the
status is "unknown", so a recommendation is withheld rather than made on a
possibly-old thesis. A held name with no thesis BUY anywhere is not "unknown":
there is nothing to disambiguate, it is "none_this_episode" with prior None.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from stock_analyzer import constants as _C
from stock_analyzer import held_stop as _hs
from stock_analyzer import trade_time as _tt

_ET = "America/New_York"


def _num_or_none(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _has_text(v) -> bool:
    if v is None:
        return False
    try:
        if pd.isna(v):
            return False
    except (TypeError, ValueError):
        pass
    return str(v).strip() != ""


def current_episode_start(ticker: str, trades_df, holdings_shares) -> dict:
    """The current holding episode's start date, via `episode_from_journal`.

    Returns {"status": <episode status>, "start": date | None, "reason": str}.
    `start` = the episode start when the journal and holdings agree ("ok"), the
    journal's own episode start when they disagree on shares ("mismatch": the
    journal's episode still applies), else None ("unreadable" / "no_history",
    or an unreadable holdings share count). `last_exit` (N1 C2b) = the ET date
    of the last full exit before the current episode, as `episode_from_journal`
    replays it; None when the journal shows none (or couldn't be replayed).
    """
    sh = _num_or_none(holdings_shares)
    if sh is None:
        return {"status": "unreadable", "start": None, "last_exit": None,
                "reason": "holdings share count could not be read"}
    ep = _hs.episode_from_journal(
        ticker, trades_df, sh, shares_tol=float(_C.HELD_STOP_SHARES_TOL))
    status = ep.get("status")
    if status == "ok":
        start = ep.get("start")
    elif status == "mismatch":
        start = ep.get("journal_start")
    else:
        start = None
    return {"status": status, "start": start, "last_exit": ep.get("last_exit"),
            "reason": ep.get("reason", "")}


def _ticker_rows(ticker: str, trades_df: pd.DataFrame) -> pd.DataFrame:
    """This ticker's journal rows in time order (UTC time, then id), with the
    ET date of each in `_d`. Rows with an unreadable traded_at are dropped, as
    `episode_from_journal` drops them."""
    if trades_df is None or len(trades_df) == 0 or "ticker" not in trades_df.columns:
        return pd.DataFrame()
    rows = trades_df[trades_df["ticker"].astype(str).str.upper().str.strip()
                     == str(ticker).upper().strip()].copy()
    if rows.empty:
        return rows
    rows["_ts"] = pd.to_datetime(rows["traded_at"], errors="coerce", utc=True,
                                 format="ISO8601")
    rows = rows.dropna(subset=["_ts"])
    sort_cols = ["_ts", "id"] if "id" in rows.columns else ["_ts"]
    rows = rows.sort_values(sort_cols, ascending=True, kind="stable")
    rows["_d"] = [_tt.et_trade_date(v) for v in rows["traded_at"]]
    return rows.reset_index(drop=True)


def _has_unreadable_thesis_buy(ticker: str, trades_df) -> bool:
    """True when this ticker has a BUY carrying a thesis whose traded_at can't be
    read: such a row can't be placed in (or out of) the current episode, so the
    caller must not guess which thesis applies."""
    if trades_df is None or len(trades_df) == 0:
        return False
    if not {"ticker", "action", "user_thesis", "traded_at"} <= set(trades_df.columns):
        return False
    rows = trades_df[trades_df["ticker"].astype(str).str.upper().str.strip()
                     == str(ticker).upper().strip()]
    if rows.empty:
        return False
    rows = rows[rows["action"].astype(str).str.upper().str.contains("BUY")]
    rows = rows[rows["user_thesis"].map(_has_text)]
    if rows.empty:
        return False
    ts = pd.to_datetime(rows["traded_at"], errors="coerce", utc=True, format="ISO8601")
    return bool(ts.isna().any())


def _closing_sell_date(rows: pd.DataFrame, after_pos: int) -> date | None:
    """ET date of the first SELL after row position `after_pos` that takes the
    replayed share total to <= the tolerance (the exit that closed that earlier
    episode); None when the journal doesn't show one. Rows are skipped exactly as
    `held_stop.episode_from_journal` skips them (an unreadable shares OR price, or
    shares <= 0), so this date and the scope's `last_exit` never disagree."""
    tol = float(_C.HELD_STOP_SHARES_TOL)
    total = 0.0
    for pos, (_, r) in enumerate(rows.iterrows()):
        action = str(r.get("action", "")).upper()
        try:
            sh = float(r.get("shares") or 0)
            float(r.get("price") or 0)   # held_stop skips a row whose price can't be read
        except (TypeError, ValueError):
            continue
        if sh <= 0:
            continue
        if "SPLIT" in action:
            total = sh      # a SPLIT row's shares is the adjusted TOTAL
        elif "BUY" in action:
            total += sh
        elif "SELL" in action:
            total -= sh
            if total <= tol and pos > after_pos:
                return r.get("_d")
            if total <= tol:
                total = 0.0
    return None


def _blank() -> dict:
    return {"status": "unknown", "thesis": None, "premortem": None,
            "buy_date": None, "entry_price": None, "traded_at": None,
            "episode_start": None, "latest_buy_date": None,
            "latest_buy_price": None, "prior": None, "unknown_reason": None}


def episode_thesis(ticker: str, trades_df, holdings_shares) -> dict:
    """The thesis (and its premortem, date, entry price) for a HELD ticker's
    current holding episode.

    Returns {"status", "thesis", "premortem", "buy_date", "entry_price",
    "traded_at" (the thesis BUY's raw stored timestamp), "episode_start",
    "latest_buy_date", "latest_buy_price", "prior"}:

    * "ok": the latest BUY with a non-blank user_thesis whose ET trade date is
      on or after the episode start. `buy_date` / `entry_price` are that BUY's;
      `premortem` its premortem_commitment (None when blank).
    * "none_this_episode": no BUY of the current episode has a thesis (also: a name
      with no journal rows at all, or none carrying a thesis, whose open position
      the journal does show). `prior` =
      {"buy_date": ET date of the latest earlier thesis BUY, "closed_on": ET
      date of the SELL that closed that earlier episode, or None when the
      journal doesn't show it}; `prior` is None when no BUY has a thesis in the
      whole history.
    * "unknown": the episode start couldn't be found, or a thesis BUY has an
      unreadable traded_at; no thesis is used. `unknown_reason` (N1 C2b) is
      "no_open_position" when the journal replay shows no open position for a name
      the holdings say is held (a closed journal, or a mismatch from zero), else
      "unreadable"; None for every other status. See `save_allowed`.

    `latest_buy_date` / `latest_buy_price`: the latest BUY of the current
    episode whether or not it carries a thesis (None when unknown), for a
    position-age readout. Never raises on a missing column or bad row.
    """
    out = _blank()
    if trades_df is None:
        out["unknown_reason"] = "unreadable"
        return out
    try:
        if _has_unreadable_thesis_buy(ticker, trades_df):
            out["unknown_reason"] = "unreadable"
            return out  # unknown: a thesis BUY with no readable time can't be placed
        rows = _ticker_rows(ticker, trades_df)
        if len(rows) == 0 or "user_thesis" not in rows.columns:
            out["status"] = "none_this_episode"
            return out
        buys = rows[rows["action"].astype(str).str.upper().str.contains("BUY")]
        thesis_buys = buys[buys["user_thesis"].map(_has_text)]

        # The episode is found BEFORE the "no thesis anywhere" exit (N1 C2b review): a
        # held name whose journal shows no open position must read "unknown" /
        # "no_open_position" (the Save is blocked) even when no BUY ever had a thesis.
        ep = current_episode_start(ticker, trades_df, holdings_shares)
        start = ep["start"]
        if start is None:
            out["unknown_reason"] = (
                "no_open_position" if ep["status"] in ("no_history", "mismatch")
                else "unreadable")
            return out  # unknown: fail closed
        out["episode_start"] = start

        if len(thesis_buys) == 0:
            # No thesis on any BUY, ever: nothing to disambiguate.
            out["status"] = "none_this_episode"
            in_ep = buys[[d is not None and d >= start for d in buys["_d"]]]
            if len(in_ep):
                out["latest_buy_date"] = in_ep.iloc[-1]["_d"]
                out["latest_buy_price"] = in_ep.iloc[-1].get("price")
            return out

        in_ep = buys[[d is not None and d >= start for d in buys["_d"]]]
        if len(in_ep):
            last = in_ep.iloc[-1]
            out["latest_buy_date"] = last["_d"]
            out["latest_buy_price"] = last.get("price")
        in_ep_thesis = thesis_buys[[d is not None and d >= start
                                    for d in thesis_buys["_d"]]]
        if len(in_ep_thesis):
            row = in_ep_thesis.iloc[-1]
            out["status"] = "ok"
            out["thesis"] = str(row["user_thesis"]).strip()
            pm = row.get("premortem_commitment")
            out["premortem"] = str(pm).strip() if _has_text(pm) else None
            out["buy_date"] = row["_d"]
            out["entry_price"] = row.get("price")
            out["traded_at"] = row.get("traded_at")
            return out

        out["status"] = "none_this_episode"
        earlier = thesis_buys[[d is not None and d < start
                               for d in thesis_buys["_d"]]]
        if len(earlier):
            erow = earlier.iloc[-1]
            out["prior"] = {"buy_date": erow["_d"],
                            "closed_on": _closing_sell_date(rows, int(erow.name))}
        return out
    except Exception:  # noqa: BLE001 - a wording helper must never break a page / lane
        out = _blank()
        out["unknown_reason"] = "unreadable"
        return out


def _md(d) -> str:
    try:
        return f"{d.month:02d}-{d.day:02d}"
    except AttributeError:
        return "?"


def prior_clause(prior: dict | None) -> str:
    """"the last one was written for the 11-09 buy, closed 11-12" ("" when no
    prior thesis exists; the closing part is left out when it isn't known)."""
    if not prior:
        return ""
    s = f"the last one was written for the {_md(prior['buy_date'])} buy"
    if prior.get("closed_on"):
        s += f", closed {_md(prior['closed_on'])}"
    return s


def prior_short(prior: dict | None) -> str:
    """"last thesis: 11-09 buy, closed 11-12" ("" when no prior thesis)."""
    if not prior:
        return ""
    s = f"last thesis: {_md(prior['buy_date'])} buy"
    if prior.get("closed_on"):
        s += f", closed {_md(prior['closed_on'])}"
    return s


def no_thesis_note(ticker: str, result: dict) -> str:
    """The coverage-note sentence for a held name with no thesis for its
    current holding, e.g. "NVDA: no thesis for this holding (the last one was
    written for the 11-09 buy, closed 11-12)"."""
    t = str(ticker).upper()
    clause = prior_clause(result.get("prior"))
    return f"{t}: no thesis for this holding" + (f" ({clause})" if clause else "")


# ── N1 C2b: scope saved thesis reviews to the current holding ────────────────
# Shown in place of the Set Thesis Save when the journal shows no open position
# for a held name: `db.update_user_thesis` writes to the most recent BUY by
# traded_at (db.py), which would be the CLOSED position's buy.
SAVE_BLOCKED_NOTE = (
    "Log the buy in the Trade Journal first; a thesis saved now would attach to "
    "the closed position's buy."
)
# Prefix of the read-only line for a held name whose episode couldn't be placed.
UNKNOWN_REVIEW_PREFIX = (
    "Latest saved review (couldn't check it was written for this holding)"
)


def save_allowed(result: dict | None) -> bool:
    """False only when `episode_thesis` is "unknown" because the journal shows no
    open position for a name the holdings say is held (`unknown_reason` ==
    "no_open_position"): a thesis saved then would attach to the closed position's
    buy. True for "ok" / "none_this_episode" and for every other unknown (the
    journal or holdings couldn't be read, so the write target is not known to be
    wrong)."""
    if not isinstance(result, dict):
        return True
    return not (result.get("status") == "unknown"
                and result.get("unknown_reason") == "no_open_position")


def held_shares_map(holdings_df) -> dict | None:
    """{TICKER: total held shares} from the holdings frame (ticker upper-cased and
    stripped, duplicate lots summed, an unreadable share count left out). None
    when `holdings_df` is None (holdings couldn't be read); {} for an empty frame
    or one without Ticker / Shares columns."""
    if holdings_df is None:
        return None
    out: dict = {}
    try:
        if holdings_df.empty or not {"Ticker", "Shares"} <= set(holdings_df.columns):
            return out
        for t, sh in zip(holdings_df["Ticker"], holdings_df["Shares"]):
            k = str(t).strip().upper()
            v = pd.to_numeric(sh, errors="coerce")
            if k and pd.notna(v):
                out[k] = out.get(k, 0.0) + float(v)
    except Exception:  # noqa: BLE001 - never raises; a partial map fails closed per name
        return out
    return out


def _blank_scope() -> dict:
    return {"start": None, "last_exit": None, "has_thesis": None}


def review_scope(trades_df, holdings_df) -> dict | None:
    """Per held ticker, what is needed to tell a saved thesis review of the
    CURRENT holding from one of an earlier position (N1 C2b, rule C).

    None when `holdings_df` is None (unscoped). Else one entry per held ticker
    (upper-cased, stripped, including names whose share count is unreadable):
    {"start": the episode start date | None, "last_exit": the ET date of the last
    full exit before it | None, "has_thesis": True ("ok") / False
    ("none_this_episode") / None (unknown)}. `trades_df` None = every entry all-None.
    A name's `start` / `last_exit` are set ONLY when the journal replay and the
    holdings agree (episode status "ok"); on a share "mismatch" they are None
    (unscoped: every review kept), as `held_stop` refuses to trust that episode.
    Tickers are normalised once and each name sees only its own rows (results are
    identical to calling per ticker on the full frame). Never raises; a failing
    ticker gets an all-None entry."""
    if holdings_df is None:
        return None
    try:
        if holdings_df.empty or "Ticker" not in holdings_df.columns:
            return {}
        shares = held_shares_map(holdings_df)
        if shares is None:   # unreachable (holdings_df is not None here); explicit anyway
            shares = {}
        held = sorted({k for k in (str(t).strip().upper()
                                   for t in holdings_df["Ticker"]) if k})
    except Exception:  # noqa: BLE001 - never raises
        return None
    if trades_df is None:
        return {t: _blank_scope() for t in held}
    by_t: dict | None = None
    try:
        if len(trades_df) > 0 and "ticker" in trades_df.columns:
            norm = trades_df["ticker"].astype(str).str.upper().str.strip()
            by_t = {k: sub for k, sub in trades_df.groupby(norm, sort=False)}
    except Exception:  # noqa: BLE001 - fall back to the full frame per name
        by_t = None
    out: dict = {}
    for t in held:
        try:
            sub = trades_df if by_t is None else by_t.get(t, trades_df.iloc[0:0])
            sh = shares.get(t)
            ep = current_episode_start(t, sub, sh)
            status = episode_thesis(t, sub, sh).get("status")
            if ep["status"] != "ok":
                # Scope ONLY on an episode the journal and holdings agree on, as
                # held_stop does: on a share "mismatch" (an unlogged split, a missed
                # trade) the replayed start / exits can be fake, and a fake full exit
                # would hide a real BROKEN verdict. start None = unscoped = every
                # review kept (today's behaviour). `episode_thesis` itself keeps its
                # journal_start rule (thesis_cluster / exit-debate callers).
                out[t] = {"start": None, "last_exit": None,
                          "has_thesis": (True if status == "ok"
                                         else False if status == "none_this_episode"
                                         else None)}
                continue
            out[t] = {"start": ep["start"], "last_exit": ep["last_exit"],
                      "has_thesis": (True if status == "ok"
                                     else False if status == "none_this_episode"
                                     else None)}
        except Exception:  # noqa: BLE001 - never raises
            out[t] = _blank_scope()
    return out


def scope_basis(scope: dict | None) -> str:
    """A string that changes exactly when the scope does (sorted (ticker, start,
    last_exit, has_thesis)); "unscoped" for None. Used in a cache stamp so a cached
    broken-thesis set is rebuilt when the holding episodes change."""
    if scope is None:
        return "unscoped"
    try:
        return repr(sorted(
            (t, str(v.get("start")), str(v.get("last_exit")), str(v.get("has_thesis")))
            for t, v in scope.items()))
    except Exception:  # noqa: BLE001 - never raises
        return "unscoped"


def thesis_buy_row(ticker: str, trades_df, result: dict | None):
    """The journal row (a Series) of the BUY that carries the current episode's
    thesis, i.e. the row `episode_thesis` read the thesis from; None unless
    `result["status"] == "ok"` or the row can't be found (matched on ticker, a BUY
    action, the thesis BUY's raw traded_at and its thesis text). Never raises."""
    try:
        if not isinstance(result, dict) or result.get("status") != "ok" or trades_df is None:
            return None
        tk = str(ticker).strip().upper()
        m = trades_df[
            (trades_df["ticker"].astype(str).str.upper().str.strip() == tk)
            & trades_df["action"].astype(str).str.upper().str.contains("BUY")
            & (trades_df["traded_at"].astype(str) == str(result.get("traded_at")))
            & (trades_df["user_thesis"].astype(str).str.strip() == result.get("thesis"))
        ]
        return m.iloc[-1] if len(m) else None
    except Exception:  # noqa: BLE001 - never raises
        return None

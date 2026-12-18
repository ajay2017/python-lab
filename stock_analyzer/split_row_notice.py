"""
SPLIT-row journal integrity (R7 C8, docs/plans/r7-failed-reads.md).

Applying a split adjusts holdings and then writes a synthetic SPLIT row to the trade
journal, so a later "Rebuild from trades" replays the post-split state instead of the
pre-split BUYs (`db.recalculate_from_trades` overwrites the holding on a SPLIT row).
If that row fails to save, the next rebuild would silently undo the split.

Two pure decisions live here (no I/O, no Streamlit, plain text; the caller escapes `$`):

1. The Home notice for a split whose row isn't saved (`still_missing`, `notice`,
   `saved_flash`, `retry_failed_flash`, `apply_flash`).
2. The Rebuild-preview cross-session guard (`preview_split_warnings`): a replay that
   would change a held share count by exactly a whole split ratio, with no SPLIT row
   after the ticker's last BUY, may be undoing a split whose row was never saved.
3. B3 C2 (`rows_hidden_by_split`, also in `preview_split_warnings`): a BUY / SELL entered
   after a SPLIT row (higher id) but dated before it (earlier `traded_at`). The replay
   orders by `traded_at` then id, so it runs that trade BEFORE the SPLIT row, which then
   overwrites the shares and cost: the trade would not count.
"""

from __future__ import annotations

import datetime as _dt
from fractions import Fraction

import pandas as pd

from stock_analyzer import trade_time
from stock_analyzer.constants import SPLIT_PREVIEW_FACTORS, SPLIT_PREVIEW_RATIO_REL_TOL

# The ratio tolerance and the split factors live in constants.py (hard rule 1).

BUTTON_LABEL = "Save the SPLIT row now"
CANT_CONFIRM_LINE = ("The trade journal couldn't be read, so the app can't confirm yet "
                     "whether the SPLIT row is there.")


# ── the Home notice ──────────────────────────────────────────────────────────

def _ticker(entry) -> str:
    rec = entry.get("record") if isinstance(entry, dict) else None
    t = rec.get("ticker") if isinstance(rec, dict) else None
    return str(t).strip().upper() if t else ""


def _split_day(value):
    """`value` (a date, datetime, Timestamp or ISO text) as a `date`, else None."""
    if value is None:
        return None
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.date()
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    try:
        ts = pd.to_datetime(str(value), errors="coerce")
    except (TypeError, ValueError):
        return None
    return None if ts is None or pd.isna(ts) else ts.date()


def still_missing(entry, trades_df) -> "bool | None":
    """Is this entry's SPLIT row still absent from the journal?

    None = can't tell (`trades_df` is None or not a readable trade frame): the notice
    stays and says so. False = the journal has a SPLIT row for the ticker whose ET
    trade date is on or after `entry["split_date"]` (the notice clears). True = no such
    row. The comparison is against the SPLIT date, not the apply date: the row's
    `traded_at` is the database's UTC now(), so an Apply after 20:00 ET is stored with
    the next UTC date, and the ET date (`trade_time.et_trade_date`) is used. A SPLIT row
    for the same ticker dated before `split_date` is an older split, not this one.
    An unusable entry (no ticker or unreadable split date) stays True: the notice stays.
    """
    if not isinstance(trades_df, pd.DataFrame):
        return None
    if not trades_df.empty and not {"ticker", "action", "traded_at"} <= set(trades_df.columns):
        return None
    tk = _ticker(entry)
    day = _split_day(entry.get("split_date") if isinstance(entry, dict) else None)
    if not tk or day is None or trades_df.empty:
        return True
    for rec in trades_df[["ticker", "action", "traded_at"]].to_dict("records"):
        # same match as db.recalculate_from_trades: a substring of the upper-cased action
        if "SPLIT" not in str(rec.get("action") or "").upper():
            continue
        if str(rec.get("ticker") or "").strip().upper() != tk:
            continue
        d = trade_time.et_trade_date(rec.get("traded_at"))
        if d is not None and d >= day:
            return False
    return True


def notice(entry, missing) -> "dict | None":
    """What Home renders for one unsaved SPLIT row, or None when nothing is owed.

    `missing` is `still_missing(entry, trades_df)`. False -> None (the row is in the
    journal; the caller drops the entry). True / None -> {"level": "warning", "text",
    "button"}; for None the text adds that the journal couldn't be read, so the app
    can't confirm yet. The button is always offered: saving again is safe to try.
    """
    if missing is False:
        return None
    t = _ticker(entry) or "This stock"
    text = (f"{t}'s split was applied to holdings, but its SPLIT row isn't in the trade "
            "journal. Save it now; until it's saved, don't use 'Rebuild from trades': "
            "replaying the pre-split buys would put the old share count back.")
    if missing is None:
        text = f"{text} {CANT_CONFIRM_LINE}"
    return {"level": "warning", "text": text, "button": BUTTON_LABEL}


def apply_flash(ticker, err=None) -> "tuple[str, str]":
    """The one-shot line left for the run after Apply when the SPLIT row didn't save."""
    why = f" ({err})" if err else ""
    return ("warning",
            f"Split applied to holdings but the SPLIT history row was not saved{why}. "
            "Do not use 'Rebuild from trades' until it is saved: replaying pre-split "
            "BUYs would overwrite your holdings. Use \"Save the SPLIT row now\" below.")


def saved_flash(ticker) -> "tuple[str, str]":
    return ("success", f"{str(ticker).strip().upper()}'s SPLIT row is now saved in the "
                       "trade journal.")


def retry_failed_flash(ticker, err=None) -> "tuple[str, str]":
    why = f" ({err})" if err else ""
    return ("error", f"The SPLIT row for {str(ticker).strip().upper()} still didn't save{why}. "
                     "Don't use 'Rebuild from trades' yet; try again.")


# ── the Rebuild-preview guard ────────────────────────────────────────────────

def _factor_label(factor: float, forward: bool) -> str:
    """"N:1" / "3:2" for a split that was applied (forward), its reverse "1:N" / "2:3"
    otherwise. Exact small-integer ratio, never "1.5:1"."""
    fr = Fraction(factor).limit_denominator(10)
    big, small = fr.numerator, fr.denominator
    return f"{big}:{small}" if forward else f"{small}:{big}"


def _ratio_label(held: float, replay: float) -> "str | None":
    """The split the replay would undo, or None.

    held ~ N x replay: the book holds N times what the replay builds, i.e. a forward N:1
    split missing from the journal (held 1000, replay 100 -> "10:1"; 1.5 -> "3:2").
    replay ~ N x held: the reverse split missing ("1:N"; "2:3" for 1.5)."""
    if held <= 0 or replay <= 0:
        return None
    for n in SPLIT_PREVIEW_FACTORS:
        if abs(held / replay - n) / n <= SPLIT_PREVIEW_RATIO_REL_TOL:
            return _factor_label(n, True)
        if abs(replay / held - n) / n <= SPLIT_PREVIEW_RATIO_REL_TOL:
            return _factor_label(n, False)
    return None


# Display cap on the ids `_hidden_line` lists (not a policy value).
_HIDDEN_LIST_MAX = 3


def _num(v) -> "float | None":
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _readable(trades_df) -> bool:
    """A trade frame the SPLIT / BUY rows can be read from (an empty frame counts)."""
    return isinstance(trades_df, pd.DataFrame) and (
        trades_df.empty or {"ticker", "action", "traded_at"} <= set(trades_df.columns))


def _split_after_last_buy(trades_df: pd.DataFrame, ticker: str) -> "bool | None":
    """True when the ticker has a SPLIT row that the replay orders after its last BUY
    (`recalculate_from_trades` sorts by traded_at then id, NaT last), False when it has
    none (or there is a BUY with no later SPLIT), None when the ticker has no BUY row."""
    cols = {"ticker", "action", "traded_at"}
    if trades_df.empty or not cols <= set(trades_df.columns):
        return None
    df = trades_df.copy()
    df["_tk"] = df["ticker"].astype(str).str.strip().str.upper()
    df["_ac"] = df["action"].astype(str).str.upper()
    df = df[df["_tk"] == ticker]
    if df.empty:
        return None
    df["_ts"] = pd.to_datetime(df["traded_at"], errors="coerce", utc=True, format="ISO8601")
    df["_id"] = (pd.to_numeric(df["id"], errors="coerce") if "id" in df.columns
                 else pd.Series(range(len(df)), index=df.index))
    # the replay's order: oldest first, id breaking ties, an unparseable time last
    df = df.sort_values(["_ts", "_id"], ascending=True, na_position="last", kind="stable")
    seq = list(df["_ac"])
    # substring matches, as db.recalculate_from_trades reads the action
    buys = [i for i, a in enumerate(seq) if "BUY" in a]
    if not buys:
        return None
    return any("SPLIT" in a for a in seq[buys[-1] + 1:])


def rows_hidden_by_split(trades_df) -> "list | None":
    """BUY / SELL rows a Rebuild would replay before a SPLIT row that then overwrites them.

    A row R is hidden by a SPLIT row S of the same ticker (stripped, upper-cased; the
    action matched as a substring of the upper-cased text, as `recalculate_from_trades`
    reads it) when R.id > S.id AND R.traded_at < S.traded_at (both parsed as the replay
    parses them: UTC ISO8601). EQUAL timestamps are not hidden: the replay breaks a tie by
    id, so the later id replays after S. A BUY / SELL whose time or id can't be read is
    skipped. A SPLIT row whose TIME can't be read is treated as +infinity (M3a,
    SplitCheckEdgeCases (2): the replay sorts an unreadable time LAST, so that row replays
    after every other row), so it hides every BUY / SELL of the ticker with a higher id (the
    id rule is kept); a SPLIT row whose id can't be read is skipped. A SPLIT row the replay
    ignores (shares or price unreadable or <= 0, `db.recalculate_from_trades`) hides nothing
    (SplitCheckEdgeCases (3)); with no `shares` / `price` column no row is ignored.
    Each R is listed once, against the latest S (by time, then id) that hides it.

    -> `[{"ticker", "id", "action", "traded_at_et", "split_id", "split_at_et"}]`, ordered
    by ticker then `traded_at`; the two dates are ET dates. `[]` = checked and clean.
    None = can't tell (not a frame, or a non-empty frame missing id / ticker / action /
    traded_at): never read as clean.
    """
    if not isinstance(trades_df, pd.DataFrame):
        return None
    if trades_df.empty:
        return []
    if not {"id", "ticker", "action", "traded_at"} <= set(trades_df.columns):
        return None
    cols = ["id", "ticker", "action", "traded_at"]
    has_amounts = {"shares", "price"} <= set(trades_df.columns)
    df = trades_df[cols + (["shares", "price"] if has_amounts else [])].copy()
    df["tk"] = df["ticker"].astype(str).str.strip().str.upper()
    df["ac"] = df["action"].astype(str).str.upper()
    df["ts"] = pd.to_datetime(df["traded_at"], errors="coerce", utc=True, format="ISO8601")
    df["rid"] = pd.to_numeric(df["id"], errors="coerce")
    df["is_split"] = df["ac"].str.contains("SPLIT", regex=False)
    if has_amounts:
        # the replay skips a row whose shares or price is unreadable or <= 0
        replays = pd.Series([_replays_row(sh, px) for sh, px in zip(df["shares"], df["price"])],
                            index=df.index, dtype=bool)
        df = df[replays | ~df["is_split"]]
    # a SPLIT row keeps an unreadable time (+infinity); every other row needs both
    df = df[df["rid"].notna() & (df["ts"].notna() | df["is_split"])]

    def _id(x):
        return int(x) if float(x).is_integer() else float(x)

    def _split_key(r):
        # +infinity sorts last: (is the time unreadable, the time, the id); sorted reverse
        # puts the latest first, an unreadable time ahead of every readable one
        return (bool(pd.isna(r.ts)), r.ts if not pd.isna(r.ts) else 0, r.rid)

    out: list = []
    for tk, grp in df.groupby("tk", sort=True):
        splits = sorted(grp[grp["is_split"]].itertuples(), key=_split_key, reverse=True)
        if not splits:
            continue
        trades = grp[~grp["is_split"] & (grp["ac"].str.contains("BUY", regex=False)
                                         | grp["ac"].str.contains("SELL", regex=False))]
        for r in sorted(trades.itertuples(), key=lambda r: (r.ts, r.rid)):
            for s in splits:                       # latest first
                if r.rid > s.rid and (pd.isna(s.ts) or r.ts < s.ts):
                    out.append({
                        "ticker": tk,
                        "id": _id(r.rid),
                        # the replay reads BUY first, then SELL
                        "action": "BUY" if "BUY" in r.ac else "SELL",
                        "traded_at_et": trade_time.et_trade_date(r.ts),
                        "split_id": _id(s.rid),
                        "split_at_et": trade_time.et_trade_date(s.ts),
                    })
                    break
    return out


def _replays_row(shares, price) -> bool:
    """Whether `db.recalculate_from_trades` applies a row with these shares / price: it reads
    `float(x or 0)` and skips a row on a TypeError / ValueError or when either is <= 0."""
    try:
        sh = float(shares or 0)
        px = float(price or 0)
    except (TypeError, ValueError):
        return False
    return not (sh <= 0 or px <= 0)


def _hidden_line(tk: str, rows: list) -> str:
    shown = ", ".join(f"#{r['id']} {r['action']} {r['traded_at_et']:%b} {r['traded_at_et'].day}"
                      for r in rows[:_HIDDEN_LIST_MAX])
    if len(rows) > _HIDDEN_LIST_MAX:
        shown += f", and {len(rows) - _HIDDEN_LIST_MAX} more"
    return (f"{tk}: {len(rows)} trade(s) entered after the {tk} split entry but dated before "
            f"it ({shown}): a rebuild replays them before the split entry, which then "
            f"replaces {tk}'s shares and cost, so they would not count.")


def preview_split_warnings(changes, trades_df) -> "list[str]":
    """One warning per changed ticker whose replay would change its held shares by
    exactly a whole split ratio and which has no SPLIT row after its last BUY.

    `changes`: `journal_rebuild.diff_holdings(...)["changed"]`, i.e.
    [{"ticker", "held", "replay"}]; None / malformed entries are skipped.
    `trades_df`: the journal the preview replayed (no extra read). A None or unusable
    frame can't show any SPLIT row, so a ratio match is warned about (never assumed fine). A ticker
    with no BUY row in a readable journal is skipped: there is no split of bought shares
    to undo. The text only ever adds an explicit tick before Apply; nothing is blocked
    beyond that tick.

    After those, one line per ticker with rows `rows_hidden_by_split` finds (named by id,
    action and ET date, at most three, then "and N more"); "Couldn't check for trades
    hidden by a split entry." when that check can't read a frame this function accepts.
    """
    out: list = []
    for c in (changes if isinstance(changes, (list, tuple)) else []):
        if not isinstance(c, dict):
            continue
        tk = str(c.get("ticker") or "").strip().upper()
        held, replay = _num(c.get("held")), _num(c.get("replay"))
        if not tk or held is None or replay is None:
            continue
        ratio = _ratio_label(held, replay)
        if ratio is None:
            continue
        if _readable(trades_df):
            if _split_after_last_buy(trades_df, tk) is not False:
                continue            # a SPLIT row follows the last BUY, or no BUY at all
        out.append(
            f"{tk}: applying this would change {held:g} → {replay:g} shares, exactly a "
            f"{ratio} split. If {tk} split since you bought it, its SPLIT row is missing "
            "from the journal and applying would undo the split.")
    # B3 C2: trades the replay would run before a later-entered SPLIT row (never raises)
    if _readable(trades_df):
        try:
            hidden = rows_hidden_by_split(trades_df)
        except Exception:
            hidden = None
        if hidden is None:
            out.append("Couldn't check for trades hidden by a split entry.")
        else:
            by_tk: dict = {}
            for r in hidden:
                by_tk.setdefault(r["ticker"], []).append(r)
            for tk in sorted(by_tk):
                out.append(_hidden_line(tk, by_tk[tk]))
    return out

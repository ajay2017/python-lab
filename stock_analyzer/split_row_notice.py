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
    return out

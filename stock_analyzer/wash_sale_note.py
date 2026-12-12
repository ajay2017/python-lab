"""Wash-sale re-buy note (entry-holds Batch A2-3, docs/plans/entry-holds-batch-a.md).

AWARENESS ONLY: it never blocks, holds or resizes a buy. Before a buy, the app says
when the same name was sold at a loss inside the last `TAX_WASH_SALE_DAYS` days, so
the owner knows the loss moves into the new shares' cost basis instead of counting
now. Not a `_GATE_FILES` member; the re-buy HOLD question is measured separately
(the Q7 readout) and does not depend on this note.

Pure: no streamlit / db / network import. Callers read the journal and pass it in;
the surfaces (Grow Today cards, Watchlist, Analysis, Journal confirm, the three
pick emails) compute the note at render / email-build time, never inside the Home
synthesis memo.

How a "loss" is read (must agree with the Q7 pre-registration in the plan):
  * per FIFO lot, from `tax_report.build_realized_lot_ledger`, so a sale that spans
    a losing lot and a gaining lot still reports the losing lot, and a sale with a
    net gain is not skipped when one lot lost;
  * `gain < 0` is a loss;
  * a lot with `gain is None` (cost unknown) is `unknown_cost`;
  * a lot closed by a SELL with no price is `unknown_cost` too: the ledger gives it
    `proceeds=None`, `gain=None`, `proceeds_known=False` (R6 C9; it used to read the
    missing price as proceeds 0 and book a full loss), so it is never counted as a loss;
  * residual, kept on purpose for now: a genuine $0 sale (price 0.0, proceeds 0.0) is
    ALSO `unknown_cost` here, not a loss, because `lot_kind` tests `not proceeds`.
    `rebuy_after_loss_readout` (a pre-registered readout) counts lots through
    `lot_kind`, so its rule is not changed under it. It cannot arise from the journal
    today: the trades DDL (stock_analyzer/db.py) declares `price numeric not null
    check (price > 0)`;
  * gains are dropped.

Dates are America/New_York (the ledger converts each trade's timestamp to ET, so a
Dec 31 21:00 ET sale stored as a Jan 1 UTC timestamp is a Dec 31 sale). The window
is inclusive on calendar days: `buy_date - TAX_WASH_SALE_DAYS <= sell_date <=
buy_date`, and a sale dated after today (ET) is ignored.

Deliberately NOT built on `tax_advisor.wash_sale_risk` /
`wash_sale_violation_after_harvest`: they take a UTC `.date()` of `traded_at`.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd

from stock_analyzer import tax_report
from stock_analyzer.constants import TAX_WASH_SALE_DAYS
from stock_analyzer.data import is_trading_day
from stock_analyzer.market_time import ET, today_et
from stock_analyzer.text_fmt import share_word

_MINUS = "−"   # U+2212, as the other money notes print a loss


def lot_kind(row) -> str:
    """Classify one `tax_report.build_realized_lot_ledger` row: "loss", "unknown_cost" or
    "gain". The single per-lot rule (the re-buy readout imports it too):
      * a NaN or missing `gain` is unknown;
      * no sale proceeds (`not proceeds`) is unknown_cost, never a loss. A SELL with no
        price now arrives as `proceeds=None` / `proceeds_known=False` (R6 C9). A genuine
        $0 sale (proceeds 0.0) is ALSO unknown_cost, a named residual kept on purpose
        because the pre-registered re-buy readout counts lots through this function.
        It cannot arise from the journal today (the trades DDL has
        `price numeric not null check (price > 0)`, db.py);
      * `gain < 0` is a loss; anything else is a gain."""
    gain, proceeds = row.get("gain"), row.get("proceeds")
    if gain is not None and gain != gain:      # NaN
        gain = None
    if not proceeds or gain is None:
        return "unknown_cost"
    return "loss" if gain < 0 else "gain"


def loss_sales(trades_df, ticker, buy_date: date, *, today: date | None = None) -> list[dict] | None:
    """Same-ticker loss (and unknown-cost) sales in the wash-sale window before `buy_date`.

    `None` when `trades_df` is None (the journal couldn't be read: never "no sales").
    Otherwise a list, one dict per (sale date, kind), oldest first:
    {"sell_date": date, "shares": float, "loss": float | None, "kind": "loss" |
    "unknown_cost"}. `loss` is the dollars lost, positive; None for `unknown_cost`.
    `today` defaults to `market_time.today_et()`.
    """
    if trades_df is None:
        return None
    tk = str(ticker or "").strip().upper()
    if not tk or trades_df.empty or "ticker" not in trades_df.columns:
        return []
    if today is None:
        today = today_et()
    start = buy_date - timedelta(days=TAX_WASH_SALE_DAYS)
    # FIFO replay is per ticker, so replaying only this name gives the same lots.
    # strip + upper: a padded / lower-case journal ticker must not hide a loss lot, and
    # mixed spellings of one name must replay as one ledger.
    norm = trades_df["ticker"].astype(str).str.strip().str.upper()
    own = trades_df[norm == tk].copy()
    if own.empty:
        return []
    own["ticker"] = tk

    agg: dict[tuple, dict] = {}
    for year in range(start.year, buy_date.year + 1):
        ledger = tax_report.build_realized_lot_ledger(own, year, today=today)
        if ledger is None:
            return None
        for r in ledger["rows"]:
            sd = r.get("sell_date")
            if sd is None or sd < start or sd > buy_date or sd > today:
                continue
            kind = lot_kind(r)
            if kind == "gain":
                continue                               # a gain: the rule doesn't apply
            loss = -float(r["gain"]) if kind == "loss" else None
            slot = agg.setdefault(
                (sd, kind), {"sell_date": sd, "shares": 0.0, "loss": None, "kind": kind})
            slot["shares"] += float(r.get("shares") or 0.0)
            if loss is not None:
                slot["loss"] = (slot["loss"] or 0.0) + loss
    return [agg[k] for k in sorted(agg)]


def effective_buy_date(now_et) -> date:
    """The date a buy placed from `now_et` would carry: that ET day if it is a trading
    day, else the next trading day (a Saturday visit -> Monday; a holiday Friday ->
    the next session). A tz-aware clock is read in New York.

    An after-hours visit on a trading day dates the buy TODAY (not the next session), so a
    sale exactly TAX_WASH_SALE_DAYS back still warns: over-warning, by design."""
    if isinstance(now_et, datetime):
        d = now_et.astimezone(ET).date() if now_et.tzinfo is not None else now_et.date()
    else:
        d = now_et
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def trade_date_et(traded_at) -> date | None:
    """The America/New_York calendar date of a trade's own `traded_at` (an ISO string,
    a datetime / Timestamp or a date), else None. An aware value is converted to ET; a
    naive one is read as UTC and then converted (the ledger's and the budget's convention).
    For the Trade Journal confirm, where a back-dated buy keeps its own date rather than
    `effective_buy_date`'s."""
    if traded_at is None:
        return None
    if isinstance(traded_at, date) and not isinstance(traded_at, datetime):
        return traded_at                           # a bare date is already a calendar day
    try:
        ts = pd.Timestamp(traded_at)
        if pd.isna(ts):
            return None
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
        return ts.tz_convert(ET).date()
    except Exception:
        return None


def _fmt_day(d: date, with_year: bool) -> str:
    return f"{d:%b} {d.day}" + (f", {d.year}" if with_year else "")


def _fmt_list(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _fmt_shares(n: float) -> str:
    s = f"{n:.4f}".rstrip("0").rstrip(".")
    return f"{s} {share_word(n)}"


_TAIL = "it moves into the new shares' cost basis and counts when you sell them, not now."


def note(ticker, sales, *, mask: bool = False) -> str | None:
    """The wash-sale note for `ticker`, or None when there is nothing to say.

    `sales` is `loss_sales`' list. With any loss sale the note is the loss note, and an
    `unknown_cost` sale in the window is added as a "(plus ...)" clause (the $ total stays
    losses-only); with only unknown-cost sales it is the unknown variant. The window line
    names the latest sale date over every sale spoken for + TAX_WASH_SALE_DAYS. `mask=True`
    (Hide values) drops the dollar figures and the share counts. Plain text with `$` in
    it: callers escape at the sink (`markdown_safe` for st.caption, `util.safe_html` for
    HTML).
    """
    if not sales:
        return None
    tk = str(ticker or "").strip().upper()
    losses = [s for s in sales if s.get("kind") == "loss"]
    unknowns = [s for s in sales if s.get("kind") == "unknown_cost"]
    if not losses and not unknowns:
        return None
    spoken = losses + unknowns
    all_days = sorted({s["sell_date"] for s in spoken})
    deadline = all_days[-1] + timedelta(days=TAX_WASH_SALE_DAYS)
    with_year = len({d.year for d in all_days} | {deadline.year}) > 1

    def _days(rows):
        return _fmt_list([_fmt_day(d, with_year) for d in sorted({r["sell_date"] for r in rows})])

    by = _fmt_day(deadline, with_year)
    window = (f"The wash-sale window runs through {by}." if len(all_days) == 1 else
              f"The window for the latest of these sales runs through {by}.")

    if losses:
        shares = sum(float(s.get("shares") or 0.0) for s in losses)
        total = sum(float(s.get("loss") or 0.0) for s in losses)
        first = f"⚠️ Wash sale: you sold {tk} at a loss on {_days(losses)}"
        if not mask:
            first += f" ({_fmt_shares(shares)}, {_MINUS}${total:,.2f})"
        if unknowns:
            if mask:
                first += f" (plus a sale on {_days(unknowns)} whose result isn't recorded)"
            else:
                u_sh = sum(float(s.get("shares") or 0.0) for s in unknowns)
                first += (f" (plus {_fmt_shares(u_sh)} sold {_days(unknowns)} "
                          f"whose result isn't recorded)")
        defers = "defers some or all of that loss" if mask else f"defers up to ${total:,.2f} of that loss"
        return f"{first}. Buying it {defers}: {_TAIL} {window}"
    shares = sum(float(s.get("shares") or 0.0) for s in unknowns)
    count = "" if mask else f" ({_fmt_shares(shares)})"
    return (f"⚠️ Wash sale: you sold {tk} on {_days(unknowns)}{count}, but the sale price or "
            f"the cost isn't recorded, so the app can't tell if it was a loss. If it was, "
            f"buying it defers that loss: {_TAIL} {window}")


def markdown_safe(text) -> str:
    """Escape `$` for a markdown caption so a pair of amounts never renders as LaTeX."""
    return str(text).replace("$", "\\$")


def notes_for_tickers(trades_df, tickers, buy_date: date, *, mask: bool = False,
                      today: date | None = None) -> dict[str, str] | None:
    """{TICKER: note} for each ticker with something to say.

    `None` when `trades_df` is None (journal unreadable: no notes, and a caller must
    not read that as "clean"); `{}` when it was read and no name has a note.
    """
    if trades_df is None:
        return None
    out: dict[str, str] = {}
    for t in dict.fromkeys(str(x or "").strip().upper() for x in (tickers or [])):
        if not t:
            continue
        text = note(t, loss_sales(trades_df, t, buy_date, today=today), mask=mask)
        if text:
            out[t] = text
    return out

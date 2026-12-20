"""The one per-ticker BUY / ADD decision 📈 Analysis builds and a second page reads.

Option B (docs/plans/option-b-research-decides.md), chunk C1a: this is a MOVE of the stack
that used to sit inline in app.py's 📈 Analysis page, not a change to it. The decision a
page shows for one ticker is the whole stack, in this order:

  1. the entry check (``entry_eligibility.analysis_entry_decision``: a not-held Buy meets
     tone / macro / news / earnings / trades / trend; a held Buy meets the trend),
  2. holdings unknown / unpriced (``sizing_path.analysis_holdings_unknown``: no size),
  3. a held name's add (``sizing_path.held_add_verdict`` + ``analysis_offer_held_add``:
     Grow Today's call, never decided here),
  4. a not-held Buy the owner sold today (``journal_read.analysis_sold_today``),
  5. the portfolio-fit holds (``analysis_fit_hold.apply``: G-05 sector, G-06 beta).

Only the full stack is the decision. Keeping it in ONE pure function means two pages
cannot drift apart (no test imports app.py). Pure: no streamlit import, no I/O. The caller
reads the session caches (app.py ``_buy_book_inputs`` / ``_buy_check_run_ctx``) and passes
the results in. Every threshold lives in the modules called here (constants.py); there is
none in this file. Never raises: any failure is a fail-CLOSED decision (no size).
"""
from __future__ import annotations

from stock_analyzer import analysis_fit_hold
from stock_analyzer import entry_eligibility as _entry_elig
from stock_analyzer import journal_read
from stock_analyzer import sector_fit
from stock_analyzer import sizing_path as _sizing_path
from stock_analyzer.data import curate_news_items
from stock_analyzer.pillar_availability import verdict_basis
from stock_analyzer.util import get_or_offline


def basis_label(bundle) -> tuple:
    """``(basis, label)``: the verdict basis ("equity" / "etf" / "withheld" / ...) and the
    recommendation label of the card that basis reads (None when withheld). Raises on a
    malformed bundle: callers wrap it (``decide`` and ``needs_run_ctx`` both do)."""
    b = verdict_basis(bundle)
    return (b, None if b == "withheld"
            else (bundle["etf_rec"] if b == "etf" else bundle["rec"])["label"])


def needs_run_ctx(results, held_set) -> bool:
    """True when any analysed ticker is a not-held Buy / Strong Buy that needs the
    per-run tone / macro / trades context built (the run context is built only then).
    A malformed bundle fails toward True: build the context, the per-ticker decision
    then fails closed on its own."""
    try:
        return any(
            _entry_elig.analysis_needs_check(
                *basis_label(r), str(t).strip().upper() in held_set)
            for t, r in results.items())
    except Exception:
        return True


def ticker_inputs(ticker, bundle, port_df) -> dict:
    """``{"sctx": dict, "news_items": list | None}``: the two per-ticker inputs the entry
    check reads, each in its own try block (a failed sector read must not drop the news,
    nor the reverse). Never raises."""
    try:
        sctx = sector_fit.sector_gate_context(ticker, bundle.get("sector"), port_df)
    except Exception:
        # R7 C11 (MacroGap leg 1): `error` lets the macro hold say "couldn't be
        # resolved" instead of "no sector label from the data provider".
        sctx = {"sector": None, "classified": False, "error": True}
    try:
        news_items = curate_news_items({ticker: bundle})
    except Exception:
        news_items = None
    return {"sctx": sctx, "news_items": news_items}


def decide(*, ticker, bundle, sctx, news_items, book, run, today, now_et, epoch) -> dict:
    """The decision dict for one ticker (``analysis_entry_decision``'s keys plus the
    later steps' ``held_add`` / ``holdings_unknown`` / ``holdings_note``), plus ``basis``,
    ``label``, ``held``, ``unpriced`` and ``sctx`` so a second page reads the same facts
    the decision was made on.

    ``book`` is app.py ``_buy_book_inputs()``'s dict (``held_set``, ``holdings_state``,
    ``unpriced``, ``memo``, ``grow``, ``beta_fit``); ``run`` is ``_buy_check_run_ctx()``'s
    (``run_ctx``, ``sold``). ``today`` an ET date, ``now_et`` an aware ET datetime,
    ``epoch`` the coordination epoch. Any exception -> a fail-CLOSED dict with
    ``decide_crashed`` True (no size; the caller says "no decision")."""
    basis = label = held = unpriced = None
    try:
        tk = str(ticker).strip().upper()
        basis, label = basis_label(bundle)
        held = tk in book["held_set"]
        out = _entry_elig.analysis_entry_decision(
            bundle=bundle, basis=basis, label=label, held=held,
            run_ctx=run["run_ctx"], sector=sctx["sector"],
            classified=sctx["classified"], news_items=news_items,
            earnings=bundle.get("earnings"), today=today, ticker=ticker,
            sector_error=sctx.get("error") is True)
        # ── S-D C2: a HELD name's add is Grow Today's call, never decided here ──
        # Holdings state first (D4): when the book can't be read, no ticker gets a
        # size -- a held name would otherwise be sized as a fresh entry. Then, for
        # every held name, Grow Today's verdict for today (read from Home's memoised
        # brief only while it still describes today and the current book) decides
        # whether any add size is offered at all.
        holdings_state = book["holdings_state"]
        unpriced = tk in book["unpriced"]
        if holdings_state == "unknown":
            out = _sizing_path.analysis_holdings_unknown(out)
        else:
            if unpriced:
                # A holding Home couldn't price is dropped from the enriched book but is
                # still in _last_held_tickers: it must NOT be read as "not held" and
                # sized as a fresh buy -- no share count at all for it.
                out = _sizing_path.analysis_holdings_unknown(
                    out, ticker=tk, unpriced=True)
            elif held:
                memo = book["memo"]
                verdict = _sizing_path.held_add_verdict(
                    ticker, book["grow"], brief_date=get_or_offline(memo, "date"),
                    today=today, brief_epoch=get_or_offline(memo, "epoch"),
                    epoch=epoch,
                    # HomeBundleAddAge: an "add" older than Home's usable read
                    # (the memo's market context carries the build time) is "unknown".
                    home_ctx=get_or_offline(
                        get_or_offline(memo, "bundle"), "_market_context"),
                    now_et=now_et)
                out = _sizing_path.analysis_offer_held_add(out, verdict)
            elif run["sold"] and tk in run["sold"]:
                # SoldTodayLeak (QB3): a not-held, priced Buy the owner SOLD today gets
                # no size ("held: you sold X today"), the same rule as 📋 Watchlist
                # and Grow Today; a known sell never reads as unread.
                out = journal_read.analysis_sold_today(out, tk)
            # Batch 4b (AnalysisSizesHeld): a not-held Buy meets the SAME hard
            # portfolio-fit holds as 📋 Watchlist (G-05 sector cap, unknown / unpriced
            # sector, G-06 beta, fit / beta couldn't be checked) before any size shows.
            # Held names (Grow Today's call) and unpriced holdings are skipped; the
            # decision is in analysis_fit_hold.
            if not held and not unpriced:
                out = analysis_fit_hold.apply(
                    out, ticker=ticker, bundle=bundle, sctx=sctx,
                    beta_fit=book["beta_fit"], holdings_state=holdings_state)
        out = dict(out)
        out.update(basis=basis, label=label, held=held, unpriced=unpriced, sctx=sctx)
        return out
    except Exception:
        return {"offer_size": False, "hold": None, "holds": [], "unchecked": [],
                "passed": [], "reason_if_no_size": "entry check couldn't run",
                # entry_checked True + hold None: the page's own crash banner fires
                # ("Not an entry today — the entry check couldn't run") and the gate
                # tiles read "not checked", so a crash is never a silent blank.
                "entry_checked": True, "crashed": True, "decide_crashed": True,
                "basis": basis, "label": label, "held": held, "unpriced": unpriced,
                "sctx": sctx if isinstance(sctx, dict) else None}

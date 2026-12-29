"""The one per-ticker BUY / ADD decision 📈 Analysis builds and a second page reads.

Option B (docs/plans/option-b-research-decides.md), chunk C1a: this is a MOVE of the stack
that used to sit inline in app.py's 📈 Analysis page, not a change to it. The decision a
page shows for one ticker is the whole stack, in this order:

  1. the entry check (``entry_eligibility.analysis_entry_decision``: a not-held Buy meets
     tone / macro / news / earnings / trades / trend / stretch (outside Grow Today's
     lane); a held Buy meets the trend),
  2. holdings unknown / unpriced (``sizing_path.analysis_holdings_unknown``: no size),
  3. a held name's add (``sizing_path.held_add_verdict`` + ``analysis_offer_held_add``:
     Grow Today's call, never decided here),
  4. a not-held Buy the owner sold today (``journal_read.analysis_sold_today``),
  5. the portfolio-fit holds (``analysis_fit_hold.apply``: G-05 sector, G-06 beta),
  6. the entry R:R bar (``entry_rr_hold.apply``: batch 1e C1; Grow Today's own names are
     exempt, an unknown lane applies it),
  7. the correlated-group cap, last (``analysis_fit_hold.apply_group``: G-39; C2b).

Only the full stack is the decision. Keeping it in ONE pure function means two pages
cannot drift apart (no test imports app.py). Pure: no streamlit import, no I/O. The caller
reads the session caches (app.py ``_buy_book_inputs`` / ``_buy_check_run_ctx``) and passes
the results in. Every threshold lives in the modules called here (constants.py); there is
none in this file. Never raises: any failure is a fail-CLOSED decision (no size).
"""
from __future__ import annotations

import logging

from stock_analyzer import act_sell_mention as _act_sell_mention
from stock_analyzer import act_today_precedence as _act_today_precedence
from stock_analyzer import analysis_fit_hold
from stock_analyzer import budget_view as _budget_view
from stock_analyzer import buy_size
from stock_analyzer import daily_budget as _daily_budget
from stock_analyzer import entry_eligibility as _entry_elig
from stock_analyzer import entry_rr_hold
from stock_analyzer import etf_candidates as _etf_candidates
from stock_analyzer import fund_buy_bar as _fund_buy_bar
from stock_analyzer import entry_stretch as _entry_stretch
from stock_analyzer import hold_reasons as _hold_reasons
from stock_analyzer import leverage_limits as _leverage_limits
from stock_analyzer import journal_read
from stock_analyzer import page_sizing as _page_sizing
from stock_analyzer import price_dispute_hold as _pdh
from stock_analyzer import sector_fit
from stock_analyzer import sizing_path as _sizing_path
from stock_analyzer import stale_withhold
from stock_analyzer.data import curate_news_items
from stock_analyzer.pillar_availability import verdict_basis
from stock_analyzer.util import finite_or_none, get_or_offline

_NO_STATE = object()  # a book with no "book_state" key reads HEAD (the key is optional)

# The legs a name's lane read decides (a Grow Today name skips each): the G-40 stretch, the entry R:R
# bar and the price dispute itself. Check names, not thresholds.
_LANE_LEGS = frozenset({
    _entry_stretch.CHECK_STRETCH, _entry_stretch.CHECK_UNREAD, entry_rr_hold.CHECK_RR,
    entry_rr_hold.CHECK_RR_UNREAD, entry_rr_hold.CHECK_RR_FAILED, _pdh.CHECK_PRICE_DISPUTE})


def _dispute_clears(out, price_check, needs_check) -> dict:
    """A NEW decision whose binding hold says what really clears it (XcheckGrowTodaySize C3a).

    For a Grow Today name this surface's own DISPUTED price read took out of the lane, a stretch or
    R:R hold can bind FIRST while every hold on the decision is one the lane read decides (the
    `_LANE_LEGS`): the name returns to a Buy the moment the two price sources agree again, so the
    binding hold's "Clears when" is the price dispute's own clear condition (the text the
    ``price_dispute`` hold on the decision already carries; no new wording). Anything else comes
    back unchanged: a decision with another kind of hold (the dispute then isn't what clears it),
    one already bound by the dispute, or one with no dispute hold to read the text from. Never
    raises."""
    try:
        if not _pdh.own_dispute(price_check, needs_check):
            return out
        hold, holds = out.get("hold"), out.get("holds")
        if not isinstance(hold, dict) or not isinstance(holds, list):
            return out
        if hold.get("check") == _pdh.CHECK_PRICE_DISPUTE:
            return out
        if any(not isinstance(h, dict) or h.get("check") not in _LANE_LEGS for h in holds):
            return out
        disp = next((h for h in holds if h.get("check") == _pdh.CHECK_PRICE_DISPUTE), None)
        clears = disp.get("clears_when") if disp is not None else None
        if not clears:
            return out
        new_hold = {**hold, "clears_when": clears}
        new_out = dict(out)
        new_out["holds"] = [new_hold if h is hold else h for h in holds]
        new_out["hold"] = new_hold
        return new_out
    except Exception:
        return out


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


def held_add_for(ticker, book, *, today, now_et, epoch) -> dict:
    """Grow Today's add call for a HELD name (``sizing_path.held_add_verdict``'s dict: state
    "add" / "paused" / "not_called" / "unknown"), read from ``book`` (app.py
    ``_buy_book_inputs()``: its ``grow`` and ``memo``) the way ``decide`` reads it. Moved out of
    ``decide`` unchanged (batch 1b C1b) so the 🥧 Position Drill-Down's Add button reads the very
    same verdict. Raises on a malformed ``book``: callers wrap it (``decide`` does).

    A6 C7 (HeldAddVerdictNoSigLeg): ``book["book_state"]`` is the dict
    ``stale_withhold.book_state`` returns (app.py ``_current_book_state``). Absent = HEAD. A
    CHANGED / UNREAD book reads "unknown" (the memo epoch is not a holdings signature, so an
    add read before a no-epoch holdings change must not size); CURRENT = HEAD; anything else
    (OFFLINE, None, a non-dict) is HEAD with no memo epoch, which the verdict reads "unknown"."""
    memo = book["memo"]
    bs = book.get("book_state", _NO_STATE)
    brief_epoch = get_or_offline(memo, "epoch")
    if bs is not _NO_STATE:
        state = bs.get("state") if isinstance(bs, dict) else None
        if state in (stale_withhold.CHANGED, stale_withhold.UNREAD):
            return {"state": "unknown",
                    "reason": stale_withhold.text(state, noun="add", surface=None),
                    "gate_id": None, "item": None}
        if state != stale_withhold.CURRENT:
            brief_epoch = None
    return _sizing_path.held_add_verdict(
        ticker, book["grow"], brief_date=get_or_offline(memo, "date"),
        today=today, brief_epoch=brief_epoch,
        epoch=epoch,
        # HomeBundleAddAge: an "add" older than Home's usable read
        # (the memo's market context carries the build time) is "unknown".
        home_ctx=get_or_offline(
            get_or_offline(memo, "bundle"), "_market_context"),
        now_et=now_et)


def fund_ctx_for(tk, book, lane_budget, today, price_held) -> dict:
    """``entry_check``'s ``fund_ctx`` for ONE not-held fund (EtfBuyBarSplit), always a dict
    that carries a ``"group"`` key: ``{"listed": entry_rr_hold.grow_listed(...) (True / False /
    None), "group": etf_candidates.held_group_state(...)}``. ``lane_budget`` is
    ``entry_rr_hold.lane_budget``'s result (Home's budget cache, trusted only for today and the
    current epoch) and ``price_held`` the same set ``in_lane`` read, so the page's list read and
    its lane read never disagree. ``book["etf_registry"]`` (app.py ``_buy_book_inputs``) absent =
    the surface doesn't carry the registry (group None = D-G not wired); the held set is the
    priced holdings plus every ticker Home last saw held (an unpriced holding still counts as
    held, as Grow Today's own held tickers do). Never raises: any failure reads the group as
    unread (the fund then holds as "No decision", never silently clear)."""
    try:
        held_all = set(book["held_set"])
        last = book.get("last_held")
        if isinstance(last, (list, tuple, set, frozenset)):
            held_all |= {str(t).strip().upper() for t in last}
        return {"listed": entry_rr_hold.grow_listed(tk, lane_budget, today,
                                                    price_held=price_held),
                "group": _etf_candidates.held_group_state(tk, book.get("etf_registry"),
                                                          held_all)}
    except Exception:
        return {"listed": None,
                "group": {"state": "unread", "why": "the fund list couldn't be read"}}


def decide(*, ticker, bundle, sctx, news_items, book, run, today, now_et, epoch,
           price_check=None, group_behind_hold: bool = False) -> dict:
    """The decision dict for one ticker (``analysis_entry_decision``'s keys plus the
    later steps' ``held_add`` / ``holdings_unknown`` / ``holdings_note``), plus ``basis``,
    ``label``, ``held``, ``unpriced`` and ``sctx`` so a second page reads the same facts
    the decision was made on.

    ``book`` is app.py ``_buy_book_inputs()``'s dict (``held_set``, ``holdings_state``,
    ``unpriced``, ``memo``, ``grow``, ``beta_fit``); ``run`` is ``_buy_check_run_ctx()``'s
    (``run_ctx``, ``sold``). ``today`` an ET date, ``now_et`` an aware ET datetime,
    ``epoch`` the coordination epoch. ``price_check`` (XcheckBuyHold C1) is
    `price_dispute_hold.ticker_input`'s result for this ticker: a not-held, non-lane Buy whose
    two price sources disagree is held (``price_dispute``), one whose price couldn't be checked
    carries a "Not checked" note; None = not wired (no hold, no note). A name Grow Today price-held
    today, or this ``price_check`` reads DISPUTED on a not-held Buy / Strong Buy, is out of Grow's lane
    (XcheckGrowTodaySize C3a). ``group_behind_hold`` (GroupCapUnnamedBehindHold) is True only for
    📈 Analysis and 🏠 Research a Stock: behind an earlier hold the correlated-group cap's call is
    added to the hold list (``analysis_fit_hold.note_group``). The 🔍 Scanner / 🔔 Catalyst rows
    never show the banner body and pay no per-row correlation cost (owner N5,
    research-report-pack.md), so they leave it False.
    Any exception -> a
    fail-CLOSED dict with ``decide_crashed`` True (no size; the caller says "no decision")."""
    basis = label = held = unpriced = None
    try:
        tk = str(ticker).strip().upper()
        basis, label = basis_label(bundle)
        held = tk in book["held_set"]
        # B3 (entry timing C1): ONE lane read per decision, shared by the price-stretch check
        # (inside the entry check) and the R:R leg below, so the two can never disagree on
        # whether this is Grow Today's own name. Unknown (None) applies both legs. The lane
        # reads Grow's list only from a Brief at the current epoch (A6 C9a-2).
        _lane_budget = entry_rr_hold.lane_budget(
            book.get("budget"), book.get("memo"), today, epoch)
        # XcheckGrowTodaySize C3a: a name Grow Today price-held today (Home's RAW budget cache,
        # which stands after a trade bumps the epoch and `_lane_budget` goes None) or this
        # surface's own just-read DISPUTED state is NOT in the lane, so the F-385 price hold, the
        # G-40 stretch leg and the R:R bar all apply, whatever an unreleased Grow allocation says.
        # The own-read half counts only where the entry check reads the price check at all (a
        # not-held Buy / Strong Buy, `analysis_needs_check`): a held name's add is Grow's call, a
        # Hold / Sell has no entry. ONE shared helper builds the set (also used by redeploy).
        _needs_check = _entry_elig.analysis_needs_check(basis, label, held)
        _price_held = entry_rr_hold.price_held_for(
            book.get("budget"), today, tk, price_check, _needs_check)
        _lane = entry_rr_hold.in_lane(
            tk, _lane_budget, book.get("allocs"), today, price_held=_price_held)
        # EtfBuyBarSplit: a NOT-held fund's two page-level inputs (listed on today's Home Grow
        # list; D-G, a held fund on the same index). A stock or a held name passes None.
        _fund_ctx = (fund_ctx_for(tk, book, _lane_budget, today, _price_held)
                     if basis == "etf" and not held else None)
        out = _entry_elig.analysis_entry_decision(
            bundle=bundle, basis=basis, label=label, held=held,
            run_ctx=run["run_ctx"], sector=sctx["sector"],
            classified=sctx["classified"], news_items=news_items,
            earnings=bundle.get("earnings"), today=today, ticker=ticker,
            sector_error=sctx.get("error") is True, grow_lane=_lane,
            price_check=price_check, fund_ctx=_fund_ctx)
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
                verdict = held_add_for(ticker, book, today=today, now_et=now_et, epoch=epoch)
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
                # Batch 1e C1 (AnalysisEntryNoRrBar): the entry R:R bar, the same hold 📋 Watchlist
                # applies (G-13). Grow Today decides its own names (today's list / non-released
                # emailed picks); a lane the page couldn't read for today is unknown, and the
                # leg then applies. Before the group step: an R:R-held name has no size on offer.
                out = entry_rr_hold.apply(
                    out, ticker=ticker, bundle=bundle,
                    lane=_lane)
                # ClusterWeightUncapped C2b: the correlated-group cap, LAST (a no-op unless a
                # size is still on offer). A held name's add stays Grow Today's call, which
                # already relays group_held_adds through sizing_path. `group_read` absent from
                # the book = not wired = no-op; `group_bundle` is a longer-history bundle for
                # the candidate's correlation when the page loaded a short one.
                out = analysis_fit_hold.apply_group(
                    out, ticker=ticker, candidate=book.get("group_bundle") or bundle,
                    group_read=book.get("group_read"))
        # XcheckGrowTodaySize C3a: a Grow Today name only this surface's own DISPUTED read took out of
        # the lane (`_lane_plain`: the lane with no price_held) is held by legs the lane would have
        # skipped; its hold then clears when the price sources agree again, not when the stretch /
        # R:R reads clear, so the banner says that (`_dispute_clears` checks it is safe to).
        _lane_plain = entry_rr_hold.in_lane(tk, _lane_budget, book.get("allocs"), today)
        if _lane_plain is True and _lane is False:
            out = _dispute_clears(out, price_check, _needs_check)
        # GroupCapUnnamedBehindHold: behind an earlier hold the correlated-group cap's call joins the
        # banner's "Also:" list (`analysis_fit_hold.note_group`; never a size, never the binding
        # hold). Only the two pages that show the banner body ask for it (`group_behind_hold`); a
        # Grow Today lane name already ran the cap on its own list, and an extra non-lane hold would
        # defeat `_dispute_clears`' guard above, so its "Clears when" text would lie.
        if (group_behind_hold is True and not held and not unpriced
                and holdings_state != "unknown" and _lane_plain is not True):
            out = analysis_fit_hold.note_group(
                out, ticker=ticker, candidate=book.get("group_bundle") or bundle,
                group_read=book.get("group_read"))
        out = dict(out)
        # The report's group row says "🏠 Grow Today decides" for a lane name the step skipped (the
        # key is set only then, so every other decision keeps its exact keys).
        if (group_behind_hold is True and not held and not unpriced
                and holdings_state != "unknown" and _lane_plain is True):
            out["group_in_lane"] = True
        # VerifyWithBrokerLines: the lane read above, carried so 📈 Analysis's withheld-verdict
        # line says whether Grow Today's buy call stands (True / False / None = unread).
        out.update(basis=basis, label=label, held=held, unpriced=unpriced, sctx=sctx,
                   grow_lane=_lane,
                   watchlist_emailed=entry_rr_hold.watchlist_emailed(tk, book.get("allocs")),
                   # C3b-4: True when 🏠 Home's 📋 Watchlist lane sizes the name today
                   # (False / None = it doesn't / the lane isn't read).
                   watchlist_lane_member=entry_rr_hold.lane_member(tk, _lane_budget))
        return out
    except Exception:
        # C1a review N3: a swallowed crash must leave a traceback in the logs.
        logging.getLogger(__name__).exception(
            "buy_decision.decide crashed for %s", ticker)
        return {"offer_size": False, "hold": None, "holds": [], "unchecked": [],
                "passed": [], "reason_if_no_size": "entry check couldn't run",
                # entry_checked True + hold None: the page's own crash banner fires
                # ("Not an entry today — the entry check couldn't run") and the gate
                # tiles read "not checked", so a crash is never a silent blank.
                "entry_checked": True, "crashed": True, "decide_crashed": True,
                "basis": basis, "label": label, "held": held, "unpriced": unpriced,
                "sctx": sctx if isinstance(sctx, dict) else None, "grow_lane": None,
                "watchlist_emailed": None, "watchlist_lane_member": None}


# ── Option B C1b: the 🏠 Research a Stock box states the app's own decision ──────
# The view is a pure function of the decision (the same `decide` dict 📈 Analysis
# reads) and a few facts the page reads from its caches. One banner, never a second
# voice beside it: the facts under it (quick_research.py) carry no advice verbs.

_CRASH_TITLE = "No decision — the buy check couldn't run"
_CRASH_BODY = "No buy or add call until it can run; reload the page to retry."
_ADD_SIZE_TEXT = "The size is on its 🏠 Grow Today card below."
# 📈 Analysis's held Hold has no sized box of its own: an add call there says where the size is.
_HOLD_ADD_SIZE_TEXT = "The size is on its 🏠 Grow Today card on Home."
# A breached stop outranks any add (protect capital first): the Research box and the Hold box say it.
_NO_ADD_STOP_BREACHED = "No add today — the stop is breached"
_ADD_BADGES = {"add": "Add today", "paused": "Add paused", "not_called": "No add today"}
_BUDGET_UNCHECKED = "today's new-position budget couldn't be checked"
_BUDGET_NOT_BUILT = "today's budget hasn't been built yet (open 🏠 Home)"


def not_a_buy_line(label) -> str:
    """The one sentence for a name whose verdict is not a Buy / Strong Buy (the app
    enters only on those); shared by the Research box and the Trade Plan."""
    return (f"Not a buy — the verdict is {label}; "
            "the app enters only on a Buy or Strong Buy.")


def show_entry_zone(basis, label, held, offer_size) -> bool:
    """Whether the Trade Plan / Scorecard may print an entry zone for a name. True only for
    a NOT-held Buy / Strong Buy with a real verdict (ETF: the etf_rec label, as
    ``basis_label`` reads it) whose entry checks leave a size on offer (``offer_size`` is
    True): a zone is where the app would enter, so a Buy the checks hold back shows "-"
    like its greyed Grow Today card (owner Q8-5). False for a held name, a Hold / Sell /
    Strong Sell and a withheld verdict. Never raises."""
    try:
        return bool(_entry_elig.analysis_needs_check(basis, label, bool(held))
                    and offer_size is True)
    except Exception:
        return False


def stop_breached(price, held_stop, *, gap_missing=False) -> bool:
    """Whether a HELD name's stop is breached, by the app's own rule
    (``act_today_precedence.is_stop_breached``, the call 📈 Analysis's ``_sa_held_protection``
    makes): ``price`` the live price, ``held_stop`` the held (ratcheted / manual) stop, a
    non-positive or unreadable one meaning no stop, ``gap_missing`` True when the holding's
    "Gap to Stop (%)" is NaN (a data gap, never a breach). Never raises (False)."""
    try:
        return _act_today_precedence.is_stop_breached(
            price, finite_or_none(held_stop) or None, gap_missing=bool(gap_missing)) is True
    except Exception:
        return False


def hold_add_box(held_add, show_add, *, built_at, ps=None, size_text=None,
                 same_size=False, stop_breached=False) -> "dict | None":
    """The add box a HELD Hold's Trade Plan shows: Grow Today's own add call relayed
    (``sizing_path.add_call_box``, the very box a held Buy shows), never a score rule of
    this page's own. None when ``show_add`` is not True (a sold-today or Reduce/Exit name
    has no add call here). A breached stop (``stop_breached`` True, see ``stop_breached``)
    is a grey "➕ No add today — the stop is breached" box whatever Grow Today says.
    ``ps`` / ``same_size`` pass straight through; ``size_text`` defaults to where the size
    is ("... Grow Today card on Home"), since a Hold has no sized box of its own. Never
    raises (a failure is the box's own "Add call not available")."""
    if show_add is not True:
        return None
    if stop_breached is True:
        return {"tone": "grey", "show_home": False, "source": None,
                "title": "➕ " + _NO_ADD_STOP_BREACHED, "body": ""}
    try:
        return _sizing_path.add_call_box(
            held_add, ps=ps, size_text=size_text or _HOLD_ADD_SIZE_TEXT,
            same_size=same_size, built_at=built_at)
    except Exception:
        return _sizing_path.add_call_box(None, built_at=built_at)


_HELD_SELL_UNKNOWN = "No sell decision — today's Act Today sell check couldn't run."


def held_sell_line(ticker, sells, held_stop, *, price=None, gap_missing=False,
                   unread_text=None) -> dict:
    """``{"state": "sold" | "breached" | "not_sold" | "unknown", "line": str | None}``: the sell call a
    HELD Sell / Strong Sell name's Trade Plan shows, RELAYED from the published Act Today
    decision (``sells`` = ``stale_withhold.analysis_read``'s ``"sells"``: on a CURRENT book every
    ticker in the verified view's sell cover, on a CHANGED book ``{ticker}`` when its sale still
    stands; None when it couldn't be verified or is withheld after a trade). Never a sell call of this page's own.

    sold      Act Today sells the name today -> ``line`` None: the page already names that
              call (``act_sell_mention.analysis_plan_note``'s warning), so no second box.
    not_sold  checked, the name is not sold -> "No sell today — Act Today doesn't sell T;
              the held stop $X is the exit." (the stop clause only when ``held_stop`` is a
              positive number).
    unknown   ``sells`` None -> "No sell decision — ... couldn't run." (A6 C7: ``unread_text``, a
              non-empty str from ``stale_withhold.analysis_read``, replaces that line with the
              withheld "No decision on T ..." sentence)
    breached not sold (or unverified) but the held stop is breached NOW (``price`` /
              ``gap_missing`` as ``stop_breached``; the sells set is Home's memoised Brief and
              never sees a breach after the build, nor a watch-the-close stop) -> ``line`` None:
              the page's own "⛔ Your stop is breached" caption carries the call alone, never a
              "No sell today" beside it. Sold wins over breached (one named call).
    The state is read from ``analysis_plan_note`` (the one reader of the sells set). Never
    raises: any failure reads as unknown."""
    try:
        t = str(ticker).strip().upper()
        note = _act_sell_mention.analysis_plan_note(t, "sell", sells, held=True)
        if note.get("act_sell") is True:
            return {"state": "sold", "line": None}
        if stop_breached(price, held_stop, gap_missing=gap_missing):
            return {"state": "breached", "line": None}
        if note.get("caption"):
            return {"state": "unknown",
                    "line": (unread_text if isinstance(unread_text, str) and unread_text
                             else _HELD_SELL_UNKNOWN)}
        stop = finite_or_none(held_stop)
        # a usable stop is a positive number: truthy (not 0) and equal to its own abs
        if stop and stop == abs(stop):
            tail = f"; the held stop ${stop:.2f} is the exit."
        else:
            tail = "."
        return {"state": "not_sold",
                "line": f"No sell today — Act Today doesn't sell {t}{tail}"}
    except Exception:
        return {"state": "unknown", "line": _HELD_SELL_UNKNOWN}


def unread_holding_line(ticker, unpriced, holdings_state) -> "str | None":
    """The "No sell decision" line for a name 📈 Analysis can't tell is held, else None.
    ``holdings_state`` "unknown" (this session couldn't read which names you hold) or
    ``ticker`` in ``unpriced`` (a holding 🏠 Home couldn't price, dropped from the priced book
    but still held): such a name must never read "not in your portfolio" / "Not a buy" on a
    Sell. Unknown holdings win (as in ``decide``). Never raises (None)."""
    try:
        if holdings_state == "unknown":
            return "No sell decision — your holdings couldn't be read this session."
        t = str(ticker).strip().upper()
        if isinstance(unpriced, (set, frozenset, list, tuple)) and t in unpriced:
            return f"No sell decision — your {t} holding couldn't be priced."
    except Exception:
        pass
    return None


def plan_kind(decision) -> str:
    """The verdict kind word ``act_sell_mention.analysis_plan_note`` reads for a decision
    ("withheld" / "sell" / "hold" / "buy"), the way 📈 Analysis picks it per branch."""
    d = decision if isinstance(decision, dict) else {}
    if d.get("basis") == "withheld":
        return "withheld"
    label = d.get("label")
    if label in ("Sell", "Strong Sell"):
        return "sell"
    if label == "Hold":
        return "hold"
    return "buy"


# A8 ResearchReportPack C1-a: the closed set of branches a `research_view` dict can come from. Every
# view carries `by`, one of these, so the report names WHICH rule produced the call without parsing
# its text. Additive: the six display keys are unchanged.
VIEW_BY = frozenset({
    "crash", "act_sell", "withheld", "holdings_unknown", "unpriced", "reduce", "stop_breached",
    "trend", "stale", "session", "budget", "add_call", "not_a_buy", "size", "buy", "entry_hold",
    "entry_crashed", "no_decision"})

# the two session badges `page_sizing.session_hold` writes (a `buy_size.research_gate` view with
# either one is the session hold; every other gate view is a size / room read). Deliberate: a session
# row whose clock couldn't be read (badge "No decision") on the NOT-held path maps to "size", while
# `_budget_gate`'s held-add session branch maps ANY session dict, an unreadable clock included, to
# "session".
_SESSION_BADGES = frozenset({"Before the open", "Market closed"})


def _view(badge, tone, title, body="", source=None, caption=None, *, by) -> dict:
    return {"badge": badge, "tone": tone, "title": title, "body": body,
            "source": source, "caption": caption, "by": by}


def _crash_view() -> dict:
    return _view("No decision", "grey", _CRASH_TITLE, _CRASH_BODY, by="crash")


def _budget_gate(budget, held, t, today=None, session=None) -> "dict | None":
    """The view that replaces "Buy today" / "Add today" when today's new-position budget
    (Home's ``_new_position_budget_cache``) leaves no room for ``t``, or None when it does.
    In order: ``budget`` None / not a dict / a state other than ok or called = couldn't be
    checked (grey, no decision); with ``today`` given, a cache built on another ET day is
    grey "No decision" too (today's budget hasn't been built yet); state "called" = no
    new-position size today (amber), worded from the cache's own reason, or from the
    leverage limit's own text when ``called_by`` names it; then the name's OWN entry (``per_ticker[T]``, the status Home's post-pass wrote
    on its Grow Today card): exhausted (the room, the remainder floor or the owner's "Not
    buying today") reads amber with the card's own short reason, unknown reads grey; then a
    whole budget with nothing left. A name with its own sized / partial / reserved entry has
    its room, so the whole-budget check skips it. Never re-words the budget's reasons.

    ``session`` (BuyWindowSplit Part 2 C4b, ``page_sizing.session_hold``'s dict; None = the default,
    byte-identical): outside the session no add or buy is sized, so a non-None ``session`` returns
    the session view (grey, the session's own badge and headline) before the budget is read, and
    never "Add today"."""
    if isinstance(session, dict):
        # one closed set of session badges (`page_sizing.session_hold`), as literals so the Scanner's
        # badge classifier can read them; anything else reads "No decision" (fail closed)
        _sb = session.get("badge")
        return _view("Before the open" if _sb == "Before the open"
                     else "Market closed" if _sb == "Market closed" else "No decision", "grey",
                     str(session.get("title") or session.get("line") or "No decision"),
                     by="session")
    badge = "No add today" if held else "Not a buy today"
    unsure = "No add decision" if held else "No decision"
    if not isinstance(budget, dict) or budget.get("state") not in ("ok", "called"):
        return _view(unsure, "grey", "No decision — " + _BUDGET_UNCHECKED, by="budget")
    if today is not None and budget.get("day") != today.isoformat():
        return _view(unsure, "grey", "No decision — " + _BUDGET_NOT_BUILT, by="budget")
    if budget.get("state") != "ok":
        if budget.get("called_by") == _leverage_limits.CALLED_BY:
            why = _hold_reasons.leverage_unsized_why(None, budget.get("leverage_max"))
        else:
            why = str(budget.get("reason") or _daily_budget.CALLED_REASON)
        return _view(badge, "amber", f"{badge} — {why}", by="budget")
    ent = get_or_offline(get_or_offline(budget, "per_ticker"), t)
    status = ent.get("status") if isinstance(ent, dict) else None
    if status == _daily_budget.BUDGET_EXHAUSTED:
        # The card's own short reason (budget_view._unsized_why), read off the same flags.
        why = str(ent.get("reason") or "").strip() or _budget_view.unsized_reason(
            _daily_budget.apply_to_sizing({"ticker": t}, ent))
        return _view(badge, "amber", f"{badge} — {why}", by="budget")
    if status == _daily_budget.BUDGET_UNKNOWN:
        why = str(ent.get("reason") or "").strip()
        return _view(unsure, "grey", "No decision — " + (why or _BUDGET_UNCHECKED), by="budget")
    if status in (_daily_budget.SIZED, _daily_budget.BUDGET_PARTIAL,
                  _daily_budget.BUDGET_RESERVED):
        return None
    why = _budget_view.no_room_why(budget)
    if why is not None:
        # whichever room is spent; a tie of two spent rooms names leverage
        return _view(badge, "amber", f"{badge} — {why}", by="budget")
    return None


def research_view(decision, *, ticker, act_note, sells_checked, reduce_call,
                  tone_state, home_state, trend_state, built_at, budget,
                  stop_breached, size, today=None, withheld_line=None,
                  withheld_caption=None, now_et=None) -> dict:
    """``{badge, tone, title, body, source, caption, by}`` (``by``: one of ``VIEW_BY``, the branch
    that made the view) for the banner on top of the
    🏠 Research a Stock box: the app's buy call (not held) or add call (held) for the
    ticker, from ``decide``'s dict. ``tone`` is green / amber / grey / red. ``act_note`` is
    ``act_sell_mention.analysis_plan_note``'s dict for the name, ``sells_checked`` whether
    today's Act Today sells could be verified, ``reduce_call`` whether the name has an open
    Reduce/Exit call, ``built_at`` Home's build time. ``budget`` is
    ``_new_position_budget_cache`` as published (None = couldn't be checked) and
    ``stop_breached`` whether the held name's stop is breached (the app's own
    ``act_today_precedence.is_stop_breached``, read by the caller). Both gate only the
    calls that would otherwise read "Buy today" / "Add today": ``budget`` a held add,
    ``size`` a not-held Buy. ``size`` is Research's own sizing for a not-held Buy
    (batch 1e C2, ``buy_size``: ``{"ask", "plan", "portfolio_value", "net_capital"}``, the
    ask and plan 📈 Analysis runs; None when the caller didn't size it, which reads "couldn't
    be checked"). It is REQUIRED, so a caller that forgets it fails loudly. ``today`` (an ET
    date, optional) makes a ``budget`` cache from another day read "No decision — today's
    budget hasn't been built yet"; None skips that check. ``withheld_line`` / ``withheld_caption``
    (A6 C7, ``stale_withhold.analysis_read``'s ``line`` / ``withheld_caption``; a HELD name only)
    say the name's sale couldn't be read after a trade: a trend-hold or Reduce/Exit view keeps
    its call and carries the caption, else the view is grey "No decision" with the line, never
    "Add today". None (default) is HEAD. ``now_et`` (BuyWindowSplit Part 2 C4b, an aware ET clock
    reading; None = the default, byte-identical) makes a held add read the session hold outside the
    session (``page_sizing.session_hold``: grey, never "Add today"). Never raises: any
    failure is the "No decision — the buy check couldn't run" view."""
    try:
        return _research_view(
            decision, ticker=ticker, act_note=act_note, sells_checked=sells_checked,
            reduce_call=reduce_call, tone_state=tone_state, home_state=home_state,
            trend_state=trend_state, built_at=built_at, budget=budget,
            stop_breached=stop_breached, size=size, today=today,
            withheld_line=withheld_line, withheld_caption=withheld_caption, now_et=now_et)
    except Exception:
        return _crash_view()


def _research_view(decision, *, ticker, act_note, sells_checked, reduce_call,
                   tone_state, home_state, trend_state, built_at, budget,
                   stop_breached, size, today=None, withheld_line=None,
                   withheld_caption=None, now_et=None) -> dict:
    d = decision
    if not isinstance(d, dict) or d.get("decide_crashed") is True:
        return _crash_view()
    t = str(ticker).strip().upper()
    held = d.get("held") is True
    note = act_note if isinstance(act_note, dict) else {}
    if held and note.get("act_sell") is True:
        line = note.get("line") or _act_sell_mention.RESEARCH_SELL_LINE.format(t=t)
        return _view("Act Today sells", "red", line, by="act_sell")
    if d.get("basis") == "withheld":
        return _view("No add decision" if held else "No decision", "grey",
                     "No decision — verdict withheld",
                     "The composite couldn't be measured, so there is no buy or add call; "
                     "the Signal line below says why.", by="withheld")
    unpriced = d.get("unpriced") is True
    if d.get("holdings_unknown") is True and not unpriced:
        return _view("No decision", "grey",
                     "No decision — your holdings couldn't be checked this session",
                     "A name you hold would read as new, so no buy or add call is made.",
                     by="holdings_unknown")
    if unpriced:
        return _view("No decision", "grey",
                     "No decision — " + str(d.get("holdings_note")
                                            or f"your {t} holding couldn't be priced"),
                     by="unpriced")
    if held:
        # A6 C7: `withheld_line` is stale_withhold's "No decision on T ..." sentence for a
        # held name whose sale couldn't be read (book changed / unread / Act Today offline).
        wl = withheld_line if isinstance(withheld_line, str) and withheld_line else None
        wc = (withheld_caption if wl is not None and isinstance(withheld_caption, str)
              and withheld_caption else None)
        if reduce_call or (note.get("show_add") is False and wl is None):
            return _view("No add today", "amber",
                         f"No add today — {t} has an open Reduce/Exit call.", caption=wc,
                         by="reduce")
        caption = (None if wl is not None
                   else None if sells_checked is True
                   else f"⚪ Today's Act Today call couldn't be checked for {t}.")
        if stop_breached is True:
            # Analysis hides its add box on a breached stop (protect capital first). Read BEFORE
            # the trend hold (batch 1b C1b, BreachedHeldAddNoExitLine): a trend-held name whose
            # stop is breached says the breach, never only "held by the trend".
            return _view("No add today", "amber", _NO_ADD_STOP_BREACHED,
                         caption=caption, by="stop_breached")
        if d.get("trend_held") is True:
            # The S&P 500 trend holds a held Buy's add too: never "Add today" beside it.
            b = _entry_elig.analysis_hold_banner(d, tone_state, home_state, trend_state)
            if b is not None:
                return _view("Not an add today", "amber", b["title"], b["body"],
                             b.get("source"), wc, by="trend")
        if wl is not None:
            # A6 C7: no decision on this name until Home re-checks; never "Add today".
            return _view("No decision", "grey", wl, by="stale")
        va = d.get("held_add")
        box = _sizing_path.add_call_box(
            va, ps=None, size_text=_ADD_SIZE_TEXT, built_at=built_at)
        state = va.get("state") if isinstance(va, dict) else None
        if state == "add":
            session = _page_sizing.session_hold(now_et) if now_et is not None else None
            gate = _budget_gate(budget, True, t, today, session=session)
            if gate is not None:
                gate["caption"] = caption
                return gate
        return _view(_ADD_BADGES.get(state, "No add decision"), box["tone"],
                     box["title"], box["body"], box["source"], caption, by="add_call")
    label = d.get("label")
    if not _entry_elig.analysis_needs_check(d.get("basis"), label, False):
        return _view("Not a buy", "grey", not_a_buy_line(label), by="not_a_buy")
    if d.get("offer_size") is True:
        # Batch 1e C2 (owner Q5 = B): a not-held Buy is "Buy today" only when 📈 Analysis's own
        # plan gives it at least one share (buy_size.research_gate), not on a spent-budget check.
        gate = buy_size.research_gate(size, t)
        if gate is not None:
            # `buy_size.research_gate` builds its own view (no `by`; buy_size.py is not edited here):
            # a copy carries the branch, "session" for the session hold's two badges, else "size".
            return {**gate, "by": "session" if gate.get("badge") in _SESSION_BADGES else "size"}
        raw = d.get("unchecked")
        whys = [str(u["why"]) for u in (raw if isinstance(raw, list) else [])
                if isinstance(u, dict) and u.get("why")]
        body = (f"Share count: ▶ Analyze {t} "
                "(it sizes against today's new-position budget).")
        if whys:
            body += " Not checked: " + "; ".join(whys) + "."
        return _view("Buy today", "green", "✅ Buy today — the entry checks pass", body,
                     by="buy")
    b = _entry_elig.analysis_hold_banner(d, tone_state, home_state, trend_state)
    if b is not None:
        # EtfBuyBarSplit: a fund the bar rules out is "Not a buy" (grey), not "Not an entry
        # today": a policy fund_bar hold ANYWHERE in the holds (an earlier stale hold can bind
        # first; the banner already takes its words from the fund hold). A fund whose check
        # couldn't run (fund_bar_unread binding) is "No decision". The up-day hold keeps the
        # amber "Not an entry today" below: it clears the same session.
        _holds = d.get("holds")
        _holds = _holds if isinstance(_holds, list) else []
        if any(isinstance(h, dict) and h.get("check") == _fund_buy_bar.CHECK_FUND_BAR
               for h in _holds):
            return _view("Not a buy", "grey", b["title"], b["body"], b.get("source"),
                         by="entry_hold")
        _bind = d.get("hold")
        if isinstance(_bind, dict) and _bind.get("check") == _fund_buy_bar.CHECK_FUND_BAR_UNREAD:
            return _view("No decision", "grey", b["title"], b["body"], b.get("source"),
                         by="entry_hold")
        return _view("Not an entry today", "amber", b["title"], b["body"], b.get("source"),
                     by="entry_crashed" if d.get("crashed") is True else "entry_hold")
    return _view("No decision", "grey",
                 "No decision — " + str(d.get("reason_if_no_size")
                                        or "the entry check gave no reading"),
                 by="no_decision")

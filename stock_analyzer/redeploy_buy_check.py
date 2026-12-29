"""One buy check for the redeploy headlines (Batch 4, docs/plans/redeploy-buy-check-batch4.md).

🏠 Home's Rebalance plan and 📡 Signals' Diversification ADD list name an "entry"
candidate on their own numbers (score, R:R). Before the headline may CALL it, the
same per-ticker check Grow Today and the 📋 Watchlist use must pass. This module is
the ONE decision; `entry_posture.redeploy_call` only renders its result and fails
CLOSED on a missing / mismatched one.

  decide(...)                  {ticker, state: pass|held, binding, holds, unchecked,
                                sentence, clears_when}
  held_tickers(rows, port_df)  every holding (priced or not) plus the frame's tickers
  beta_fit_inputs(...)         {"portfolio_beta", "fit_state"} as Grow Today reads them
  bundle_beta(bundle)          the bundle's risk_metrics beta (the Watchlist's read)
  grow_ticker_hold(...)        Grow Today's own per-ticker hold for a name, or None
  grow_day_hold(...)           Grow Today's whole-day `entry_hold`, or None
  classified_sectors(cands, port_df)  the displayed candidates' classified sectors
  section_unpriced_caption()   the one caption under the section
  not_listed_caption(dropped, unpriced)  the caption for held names left off the list

LEG ORDER (the order of `holds`): bundle_missing, grow_held, already_held,
sold_today, the shared `entry_eligibility.entry_check` legs (stale, macro, news,
earnings, journal, then the S&P 500 trend when `trend_state` is passed: entry-holds
Batch A1, then the price stretch when `as_of` is passed: B3), the correlated-group cap when `group_read` is passed (ClusterWeightUncapped C2b),
the G-06 beta read, the unpriced-sector hold. (The price-dispute hold, XcheckGrowTodaySize C3a, is
the LAST `entry_check` leg: an abstention that binds after every policy hold.) `binding` is the
first hold that is NOT an abstention (a check that couldn't run), else the first hold,
so a real policy hold is never hidden behind "couldn't check". The unpriced-sector
hold and the "couldn't check" kinds are abstentions: no gate id, no ledger row.

Pure: no clock (``today`` is passed in), no I/O, no streamlit; every threshold comes
from the modules called (and `constants`). Inputs are never mutated. `decide` never
raises: any exception reads as a hold (`check_failed`). No sentence contains a dollar
sign or bold markers (the caller interpolates them into markdown).
"""
from __future__ import annotations

from stock_analyzer import buy_check_state, entry_eligibility, journal_read, macro_read
from stock_analyzer import macro_sector_gate, sector_fit, sector_unpriced
from stock_analyzer import beta_fit_gate
from stock_analyzer import entry_stretch
from stock_analyzer import own_chart_hold
from stock_analyzer import price_dispute_hold
from stock_analyzer import group_cap, group_cap_surfaces
from stock_analyzer import unpriced_share
from stock_analyzer import trend_hold
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import PORTFOLIO_BETA_CEILING, TICKER_BETA_CRITICAL

STATE_PASS = "pass"
STATE_HELD = "held"

CHECK_BUNDLE_MISSING = "bundle_missing"
CHECK_GROW_HELD = "grow_held"
CHECK_ALREADY_HELD = "already_held"
CHECK_SOLD_TODAY = journal_read.CHECK_SOLD_TODAY
CHECK_FAILED = "check_failed"

# Grow Today `grow_today` buckets that hold ONE named pick (item["ticker"]). new_picks
# and overflow_picks are NOT holds. A drift guard in tests pins this against every
# "*_picks" key daily_briefing builds. The item shapes (read from daily_briefing):
#   macro_blocked_picks / sector_blocked_picks / sector_unknown_picks: `reason`
#   beta_blocked_picks / beta_unknown_picks / fit_unpriced_picks /
#   earnings_unknown_picks / price_held_picks / flat_day_held: `reason` + `clears_when`
#   deterioration_held_picks / deterioration_unread_picks (D1 C3): `reason` + `clears_when`
#   earnings_waiting: `label` + `one_liner` (no `reason`)
#   news_skipped: `label` + `one_liner` (`reason` only on the G-30 negative-news skip)
_GROW_PICK_HOLD_BUCKETS = (
    "macro_blocked_picks",
    "sector_blocked_picks",
    "sector_unknown_picks",
    "beta_blocked_picks",
    "beta_unknown_picks",
    "fit_unpriced_picks",
    "earnings_unknown_picks",
    # D1 C3: a pick / mover / ETF pick whose own chart reads EXIT (G-42g for a stock) / couldn't
    # be read (an abstention); the policy hold is named before the price abstention
    "deterioration_held_picks",
    "deterioration_unread_picks",
    # XcheckGrowTodaySize C1: a pick / mover / ETF pick whose two price sources disagree
    "price_held_picks",
    "earnings_waiting",
    "news_skipped",
    "flat_day_held",
    # ClusterWeightUncapped C2a: the correlated-group cap's holds (the item's own reason and
    # clears_when; gate id G-39g for a firm hold)
    "group_held_picks",
    "group_held_adds",
    # an overflow name the cap held (C2b: the relay the C2a reviewer asked for; the direct leg
    # below covers a name Grow Today never carried)
    "group_held_other",
)

# What a bucket's hold clears on when the item carries no `clears_when` of its own.
_GROW_DEFAULT_CLEARS = {
    "macro_blocked_picks": "when the release is out",
    "sector_blocked_picks": "when the sector is back under its hard cap",
    "sector_unknown_picks": "when the sector can be identified",
    "earnings_waiting": "after the earnings report",
    "news_skipped": "when its news and signals no longer conflict",
    "price_held_picks": "when its two price sources agree again",
    "deterioration_held_picks": "when its own chart no longer reads EXIT",
    "deterioration_unread_picks": "when its own chart can be read",
}
_GROW_FALLBACK_CLEARS = "when 🏠 Grow Today no longer holds it"

# Checks that are "a check that couldn't run", not a policy gate. The shared
# `entry_eligibility._ABSTENTION_CHECKS` plus this module's own.
_ABSTENTIONS = frozenset(entry_eligibility._ABSTENTION_CHECKS | {
    CHECK_BUNDLE_MISSING, "beta_unknown", "fit_unknown", sector_unpriced.CHECK,
    CHECK_FAILED,
    # the correlated-group cap's two no-decision kinds (a firm "group" hold is a policy hold)
    group_cap.CHECK_GROUP_UNMEASURED, group_cap.CHECK_GROUP_UNREAD,
})

_NO_BETA_PARTS = "neither the book's beta nor {t}'s could be read"


# ── small helpers ────────────────────────────────────────────────────────────
def _plain(text) -> str:
    """No dollar sign and no bold marker survives into a sentence."""
    return str(text if text is not None else "").replace("**", "").replace("$", "").strip()


def _clears(text) -> str:
    """A clear condition that reads after "It returns ": a phrase already starting
    with a preposition / conjunction is kept, a bare condition gets "when ". """
    t = _plain(text)
    if not t:
        return ""
    low = t.lower()
    for lead in ("when ", "at ", "on ", "after ", "once ", "in ", "if "):
        if low.startswith(lead):
            return t
    return "when " + t


def _sentence(text) -> str:
    t = _plain(text)
    return t if (not t or t.endswith((".", "!", "?"))) else t + "."


def _leg(check, sentence, clears_when, *, reason=None, gate_value=None) -> dict:
    return {
        "check": check,
        "reason": _plain(reason if reason is not None else sentence),
        "sentence": _sentence(sentence),
        "clears_when": _clears(clears_when),
        "gate_value": gate_value,
    }


def _ticker(value) -> str:
    return str(value if value is not None else "").strip().upper()


def _upper_set(values) -> "set | None":
    if values is None:
        return None
    try:
        return {_ticker(v) for v in values if _ticker(v)}
    except Exception:
        return None


# ── inputs ───────────────────────────────────────────────────────────────────
def bundle_beta(bundle) -> "float | None":
    """The bundle's risk_metrics beta (the Watchlist's read), None when absent or
    unreadable (NaN / inf / bool / non-numeric). Never raises."""
    try:
        if not isinstance(bundle, dict):
            return None
        rm = bundle.get("risk_metrics")
        return buy_check_state.beta_or_none(rm.get("beta") if isinstance(rm, dict) else None)
    except Exception:
        return None


def held_tickers(held_rows, port_df) -> "set | None":
    """Every holding's upper-cased ticker, priced or not: the frame's tickers plus the
    holdings the priced frame left out (`buy_check_state.unpriced_holdings`). An empty
    book reads an empty set (a true zero). None when the rows (or the frame) can't be
    read, so the caller's fit leg HOLDS instead of reading "nothing held". Never raises."""
    try:
        fs = buy_check_state.fit_state(held_rows, port_df)
        if fs["state"] == buy_check_state.FIT_FLAT:
            return set()
        if fs["state"] != buy_check_state.FIT_READY:
            return None
        unpriced = fs.get("unpriced")
        if not isinstance(unpriced, dict):
            return None
        out = {_ticker(t) for t in unpriced}
        if "Ticker" not in port_df.columns:
            return None
        out |= {_ticker(t) for t in port_df["Ticker"].tolist()}
        out.discard("")
        out.discard("NAN")
        return out
    except Exception:
        return None


def beta_fit_inputs(port_risk, held_rows, port_df, *, cost_rows=None) -> dict:
    """``{"portfolio_beta", "fit_state"}`` the way 🏠 Home's `_brief_beta_fit` gives it to
    Grow Today: the book beta from `port_risk` (None = unread, kept None) and
    `buy_check_state.fit_state(held_rows, port_df)`. A one-line delegate to
    `unpriced_share.beta_fit` (R7 C3, the ONE G-06 producer): when a holding the frame
    left out is more of the book than the unmeasured cap allows (alone or with the young
    holdings), the beta reads None, so G-06 holds a high-beta buy as `beta_unknown`.
    `cost_rows` supplies shares and cost when `held_rows` are bare ticker strings. The
    extra `beta_unpriced` key is for logging; every caller reads the two keys above.
    Never raises."""
    return unpriced_share.beta_fit(port_risk, held_rows, port_df, cost_rows=cost_rows)


def _grow_is_today(grow, *, brief_date, today, brief_epoch, epoch) -> bool:
    """Grow Today's dict describes TODAY's session and the current book: the brief's
    date equals today's (first 10 characters) and its coordination epoch equals the
    page's. Same two legs as `sizing_path.held_add_verdict`."""
    if not isinstance(grow, dict):
        return False
    bd = str(brief_date).strip()[:10] if brief_date is not None else ""
    td = str(today).strip()[:10] if today is not None else ""
    if not bd or not td or bd != td:
        return False
    return brief_epoch is not None and brief_epoch == epoch


def grow_ticker_hold(grow, ticker, *, brief_date, today, brief_epoch, epoch) -> "dict | None":
    """Grow Today's own hold of ``ticker`` today, or None.

    None unless the brief's date is today's AND its epoch is the page's (a stale brief
    says nothing about today). Otherwise the first bucket of `_GROW_PICK_HOLD_BUCKETS`
    carrying an item for the ticker gives ``{"bucket", "reason", "clears_when",
    "gate_id"}``; the reason is the item's own `reason`, else its `one_liner`, else its
    `label` (earnings_waiting / news_skipped carry labels). Never raises."""
    try:
        if not _grow_is_today(grow, brief_date=brief_date, today=today,
                              brief_epoch=brief_epoch, epoch=epoch):
            return None
        want = _ticker(ticker)
        if not want:
            return None
        for bucket in _GROW_PICK_HOLD_BUCKETS:
            items = grow.get(bucket)
            if not isinstance(items, (list, tuple)):
                continue
            for it in items:
                if not (isinstance(it, dict) and _ticker(it.get("ticker")) == want):
                    continue
                reason = (it.get("reason") or it.get("one_liner") or it.get("label")
                          or "Grow Today holds it today")
                clears = (it.get("clears_when") or _GROW_DEFAULT_CLEARS.get(bucket)
                          or _GROW_FALLBACK_CLEARS)
                return {"bucket": bucket, "reason": _plain(reason),
                        "clears_when": _plain(clears), "gate_id": it.get("gate_id")}
        return None
    except Exception:
        return None


def grow_day_hold(grow, *, brief_date, today, brief_epoch, epoch) -> "dict | None":
    """Grow Today's whole-day `entry_hold` (every pick, ETF pick and add held) when it
    is a dict AND the brief's date + epoch are today's, else None. A caller passes the
    result to `entry_eligibility.journal_hold_note(grow_entry_hold=...)`. Never raises."""
    try:
        if not _grow_is_today(grow, brief_date=brief_date, today=today,
                              brief_epoch=brief_epoch, epoch=epoch):
            return None
        hold = grow.get("entry_hold")
        return hold if isinstance(hold, dict) else None
    except Exception:
        return None


# ── the decision ─────────────────────────────────────────────────────────────
def _beta_legs(ticker, bd) -> "dict | None":
    """The G-06 leg for a `beta_fit_gate.decide` result (blocked / unknown), else None."""
    state = bd.get("state")
    if state == beta_fit_gate.STATE_PASS:
        return None
    pb, tb = bd.get("port_beta"), bd.get("ticker_beta")
    if state == beta_fit_gate.STATE_BLOCKED:
        return _leg(
            "beta",
            (f"Your book's beta is {pb:.2f}, above the {PORTFOLIO_BETA_CEILING:.1f} limit, "
             f"and {ticker}'s beta is {tb:.2f} (over {TICKER_BETA_CRITICAL:.1f}), so this "
             "buy would add to the book's market sensitivity. 🏠 Grow Today and the "
             "📋 Watchlist apply the same check."),
            f"when the book's beta is back at or under {PORTFOLIO_BETA_CEILING:.1f}",
            gate_value=tb)
    kind = bd.get("kind")
    pb_read = buy_check_state.beta_or_none(pb) is not None
    tb_read = buy_check_state.beta_or_none(tb) is not None
    if kind == "beta_unknown":
        if not pb_read and not tb_read:
            why = _NO_BETA_PARTS.format(t=ticker)
        elif not pb_read:
            why = "the book's beta couldn't be computed"
        else:
            why = f"{ticker}'s beta couldn't be read"
        check = "beta_unknown"
    else:
        why = "your holdings couldn't be loaded and priced"
        check = "fit_unknown"
    return _leg(
        check,
        f"The portfolio-beta check couldn't run: {why}. That's a reason to pause, not a "
        "green light.",
        "at the next Home build or scan that can read it")


def _entry_leg(tk, hold, sector, news_ctx, macro_map, is_etf) -> dict:
    """Map one `entry_check` hold to a leg with this module's wording."""
    check = hold.get("check")
    reason = hold.get("reason")
    clears = hold.get("clears_when")
    gv = hold.get("gate_value")
    if check == "stale":
        return _leg(check, f"Its data needs a refresh ({reason}).", clears,
                    reason=reason, gate_value=gv)
    if check == "macro":
        ev = macro_sector_gate.decide(sector, macro_map, is_etf=is_etf)["event_reason"]
        ev = ev or str(reason or "").replace("macro event · ", "")
        if sector:
            lead = f"A HIGH-impact macro event is due for {sector}: {ev}. "
            tail = f"New {sector} entries wait for the release."
        else:
            lead = f"A HIGH-impact macro event is due: {ev}. "
            tail = "New entries wait for the release."
        return _leg(check, lead + tail, "when the release is out", reason=reason,
                    gate_value=gv)
    if check == macro_read.CHECK_UNREAD:
        return _leg(check, "The macro-event calendar couldn't be read, so an imminent "
                           "release can't be ruled out.", clears, reason=reason)
    if check == "macro_unknown_sector":
        return _leg(check, reason, clears, reason=reason)
    if check == "news":
        c = hold.get("gate_value")
        n = news_ctx.get("n") if isinstance(news_ctx, dict) else None
        if isinstance(c, (int, float)) and n:
            return _leg(check, f"Its recent news is negative ({c:+.2f} average across "
                               f"{n} headlines).", clears, reason=reason, gate_value=c)
        return _leg(check, f"Its recent news is negative ({reason}).", clears, reason=reason)
    if check == "earnings":
        when = "today" if gv == 0 else f"in {gv}d"
        return _leg(check, f"It reports earnings {when}.", clears, reason=reason,
                    gate_value=gv)
    if check == buy_check_state.CHECK_EARNINGS_UNKNOWN:
        return _leg(check, f"Its next earnings date couldn't be confirmed ({reason}).",
                    clears, reason=reason)
    if check == journal_read.CHECK_UNREAD:
        return _leg(check, f"Your trade journal couldn't be read, so the app can't tell "
                           f"whether you sold {tk} today.", clears, reason=reason)
    if check == trend_hold.CHECK_TREND:
        return _leg(check, f"The market trend holds new entries: {reason}.", clears,
                    reason=reason)
    if check == trend_hold.CHECK_UNREAD:
        return _leg(check, "The S&P 500 trend couldn't be read, so the app can't tell "
                           "whether it is Weakening or Falling.", clears, reason=reason)
    if check == entry_stretch.CHECK_STRETCH:
        return _leg(check, f"Its price is stretched: {reason}.", clears, reason=reason,
                    gate_value=gv)
    if check == entry_stretch.CHECK_UNREAD:
        # the hold's reason already reads "the price stretch couldn't be measured (WHY)":
        # keep only WHY inside this sentence's own parenthesis
        why = str(reason or "")
        if why.endswith(")") and "(" in why:
            why = why[why.rindex("(") + 1:-1]
        return _leg(check, f"Its price stretch couldn't be measured ({why}).", clears,
                    reason=reason)
    if check == own_chart_hold.CHECK_HOLD:
        # D1 C2 (G-42): the reason already reads "own chart reads EXIT (...); clears at or above
        # about P" (the clearing clause is part of the reason: Home relays the reason only)
        return _leg(check, f"Its {reason}.", clears, reason=reason, gate_value=gv)
    if check == own_chart_hold.CHECK_UNREAD:
        # the reason reads "its own chart couldn't be read (WHY)": a no-decision, not a pass
        txt = str(reason or "its own chart couldn't be read")
        return _leg(check, f"{txt[:1].upper() + txt[1:]}, so a broken chart can't be ruled out.",
                    clears, reason=reason)
    if check == price_dispute_hold.CHECK_PRICE_DISPUTE:
        # XcheckGrowTodaySize C3a: the reason already names the ticker and the leg
        return _leg(check, f"{reason}.", "its two price sources agree again", reason=reason,
                    gate_value=gv)
    return _leg(str(check), reason or "A buy check held it", clears, reason=reason)


def decide(*, ticker, bundle, port_df, macro_map, trades_read, sold_today, held,
           beta_fit, news_items, today, grow_item=None, lane="pick",
           trend_state=None, group_read=None, as_of=None, grow_lane=None,
           price_check=None) -> dict:
    """The one buy check for a redeploy headline's candidate.

    ``ticker`` the candidate; ``bundle`` its data bundle (None = not loaded: a
    `bundle_missing` hold); ``port_df`` the enriched book (only to place the sector
    with `sector_fit.sector_gate_context`); ``macro_map`` `entry_eligibility.macro_block_map`
    (None = the calendar couldn't be read: a hold); ``trades_read`` False when the strict
    journal read failed; ``sold_today`` the set `sold_today.tickers_sold_on` returned
    (None = unreadable: held like an unread journal); ``held`` `held_tickers(...)`
    (None = holdings unreadable: the fit leg holds); ``beta_fit`` `beta_fit_inputs(...)`
    (the same read Grow Today's beta hold uses); ``news_items`` the ticker's
    `curate_news_items` list (None = the read raised; news that couldn't be checked does
    not hold); ``today`` the ET date; ``grow_item`` `grow_ticker_hold(...)` for this name;
    ``lane`` "pick" (Home) or "watchlist" (Signals), which only words the unpriced
    sector's clear condition; ``trend_state`` `trend_hold.state_from`'s result (entry-
    holds Batch A1): a hold holds the name (`trend`), an unknown one holds it as the
    abstention `trend_unread`, a clear one and None (not wired) hold nothing; ``group_read``
    the correlated-group read (`group_cap.read`, or Home's published one; ClusterWeightUncapped
    C2b): a firm hold holds the name (`group`, a policy hold), a no-decision holds it as the
    abstention `group_unmeasured` / `group_unread`, a clear one and None (not wired) hold nothing;
    ``as_of`` (B3 / entry timing C1) the ET date the price stretch is measured as of (None = not
    wired: no stretch hold) and ``grow_lane`` the caller's `entry_rr_hold.in_lane` read for this
    ticker (True = 🏠 Grow Today's own name: the stretch check passes; this module can't import
    `entry_rr_hold`, an import cycle): a stretch beyond the limit holds the name (`stretch`, a
    policy hold), a stretch that can't be measured holds it as the abstention `stretch_unread`;
    the same ``as_of`` runs the own-chart check (D1 C2, G-42): a chart reading EXIT holds the name
    (`deterioration`, a policy hold, no lane bypass), one that can't be read holds it as the abstention
    `deterioration_unread`;
    ``price_check`` (XcheckGrowTodaySize C3a) `price_dispute_hold.ticker_input`'s result for this
    name (the caller's stamped read): a disputed one holds the name (`price_dispute`, an
    abstention) and takes it out of the Grow lane (``grow_lane`` read False: the stretch leg
    applies too), an unchecked one adds the "couldn't be checked against a second source" note to
    ``unchecked``, None = not wired. A ``grow_item`` (🏠 Grow Today already holds the name) reads no
    price check: the dispute is Grow's own hold, never a second voice.

    Returns ``{"ticker", "state": "pass"|"held", "binding", "holds", "unchecked",
    "sentence", "clears_when"}``. Each hold / `binding` is ``{"check", "reason",
    "sentence", "clears_when", "gate_value"}``. A pass has no holds. ANY exception reads
    as held (`check_failed`). Never raises."""
    tk = _ticker(ticker)
    try:
        holds: list = []
        unchecked: list = []

        def _add(leg):
            if leg is not None and all(h["check"] != leg["check"] for h in holds):
                holds.append(leg)

        b_ok = isinstance(bundle, dict)
        if bundle is None:
            _add(_leg(CHECK_BUNDLE_MISSING,
                      "Its data couldn't be loaded, so its buy checks couldn't run.",
                      "when its data loads — reload the page"))
        elif not b_ok:
            raise TypeError("bundle must be a dict")

        if isinstance(grow_item, dict):
            why = _plain(grow_item.get("reason") or "Grow Today holds it today")
            _add(_leg(CHECK_GROW_HELD,
                      f"🏠 Grow Today holds it today: {why}",
                      grow_item.get("clears_when") or _GROW_FALLBACK_CLEARS,
                      reason=why))

        held_set = _upper_set(held)
        fs = beta_fit.get("fit_state") if isinstance(beta_fit, dict) else None
        unpriced = fs.get("unpriced") if isinstance(fs, dict) else None
        if held_set is None:
            _add(_leg("fit_unknown",
                      "The portfolio-beta check couldn't run: your holdings couldn't be "
                      "loaded and priced. That's a reason to pause, not a green light.",
                      "at the next Home build or scan that can read it"))
        elif tk in held_set:
            if isinstance(unpriced, dict) and tk in {_ticker(u) for u in unpriced}:
                _add(_leg(CHECK_ALREADY_HELD,
                          f"You already hold {tk}; it couldn't be priced this run, so it "
                          "dropped out of the book this list was built from.",
                          "when it can be priced again — re-checked at the next Home build"))
            else:
                _add(_leg(CHECK_ALREADY_HELD,
                          f"You already hold {tk}, so this isn't a new entry.",
                          "when you no longer hold it"))

        sold = _upper_set(sold_today)
        if sold is not None and tk in sold:
            _add(_leg(CHECK_SOLD_TODAY,
                      f"You sold {tk} today; the app doesn't suggest buying a name back "
                      "the same day.", "on the next ET trading day"))

        # Sector: the same placement the Watchlist and Analysis use.
        sctx = sector_fit.sector_gate_context(
            tk, bundle.get("sector") if b_ok else None, port_df)
        sector = sctx["sector"] if sctx.get("classified") else None
        news_ctx = entry_eligibility.news_ctx_from_items(news_items)
        raw_earn = bundle.get("earnings") if b_ok else None
        earn_days = entry_eligibility._days_until(raw_earn, today) if raw_earn else None
        # A sold-set that couldn't be read is a journal that couldn't be read.
        journal_ok = (trades_read is not False) and (sold_today is not None)
        # A held name reads no price check, as 📈 Analysis reads none for one (F-385 scope): its
        # already_held hold binds, and a dispute leg behind it would be a second voice (C3a r2).
        _pc = (None if isinstance(grow_item, dict)
               or (held_set is not None and tk in held_set) else price_check)
        # XcheckGrowTodaySize C3a: a name whose OWN price read is DISPUTED is out of Grow Today's
        # lane whatever the caller's `grow_lane` says, so the stretch and the dispute legs both
        # apply (the same `own_dispute` test `entry_rr_hold.price_held_for` uses for 📈 Analysis /
        # 🏠 Research / 📋 Watchlist). A redeploy target is a new buy; a held name already carries
        # the already_held hold, so the test reads it the same way the leg above does.
        if price_dispute_hold.own_dispute(_pc, tk not in (held_set or ())):
            grow_lane = False
        res = entry_eligibility.entry_check(
            bundle=bundle if b_ok else None, tone_state=None, sector=sector,
            macro_map=macro_map, news=news_ctx, earnings_days=earn_days, ticker=tk,
            news_read_failed=news_items is None, trades_read=journal_ok,
            trend_state=trend_state, as_of=as_of, grow_lane=grow_lane, price_check=_pc,
            checks=(entry_eligibility.check_stale, entry_eligibility.check_macro,
                    entry_eligibility.check_news, entry_eligibility.check_earnings,
                    entry_eligibility.check_journal, entry_eligibility.check_trend,
                    entry_eligibility.check_stretch, entry_eligibility.check_deterioration,
                    entry_eligibility.check_price_dispute))
        is_etf = b_ok and bundle.get("asset_type") == ASSET_TYPE_ETF
        for h in res["holds"]:
            _add(_entry_leg(tk, h, sector, news_ctx, macro_map, is_etf))
        unchecked = [dict(u) for u in res["unchecked"]]

        # The correlated-group cap, after the trend leg (C2b): the same decision Grow Today and
        # the Watchlist read, on this name's own bundle. Not wired (None) holds nothing.
        if group_read is not None:
            gd = group_cap_surfaces.decide_for(group_read, tk, bundle if b_ok else None)
            if gd["decision"] != group_cap.CLEAR:
                _add(_leg(gd["check"], gd["reason"], gd["clears_when"],
                          gate_value=gd["lo"] if gd["decision"] == group_cap.HELD else None))

        bd = beta_fit_gate.decide(
            port_beta=beta_fit.get("portfolio_beta") if isinstance(beta_fit, dict) else None,
            ticker_beta=bundle_beta(bundle), fit_state=fs)
        _add(_beta_legs(tk, bd))

        if isinstance(fs, dict) and fs.get("state") == buy_check_state.FIT_READY \
                and isinstance(unpriced, dict) and sector is not None:
            up = sector_unpriced.decide(sector, unpriced, lane=lane)
            if up is not None:
                _add(_leg(sector_unpriced.CHECK, up["reason"], up["clears_when"]))

        binding = next((h for h in holds if h["check"] not in _ABSTENTIONS),
                       holds[0] if holds else None)
        return {
            "ticker": tk,
            "state": STATE_HELD if holds else STATE_PASS,
            "binding": binding,
            "holds": holds,
            "unchecked": unchecked,
            "sentence": binding["sentence"] if binding else "",
            "clears_when": binding["clears_when"] if binding else "",
        }
    except Exception:
        leg = _leg(CHECK_FAILED, "Its buy checks couldn't be completed, so it isn't "
                                 "confirmed as an entry here.",
                   "at the next Home build or page load that can run them")
        return {"ticker": tk, "state": STATE_HELD, "binding": leg, "holds": [leg],
                "unchecked": [], "sentence": leg["sentence"],
                "clears_when": leg["clears_when"]}


def classified_sectors(candidates, port_df) -> list:
    """The CLASSIFIED sectors of the displayed candidates, sorted and unique: the same
    placement `decide` uses (`sector_fit.sector_gate_context(ticker, raw_sector, port_df)`),
    so the section caption and the per-name hold never disagree. ``candidates`` is an
    iterable of ``(ticker, raw_sector)`` pairs (``raw_sector`` the bundle's provider
    sector, None when there is none); a candidate the app can't classify is skipped (the
    sector-unknown hold covers it). Never raises: unreadable input reads as no sectors."""
    try:
        out: set = set()
        for pair in (candidates or ()):
            try:
                tk, raw = pair
                ctx = sector_fit.sector_gate_context(_ticker(tk), raw, port_df)
                if ctx.get("classified") and str(ctx.get("sector") or "").strip():
                    out.add(str(ctx["sector"]).strip())
            except Exception:
                continue
        return sorted(out)
    except Exception:
        return []


def section_unpriced_caption(sectors, unpriced) -> "str | None":
    """The one caption under a redeploy section when a displayed candidate's sector is
    affected by a holding that couldn't be priced (`sector_unpriced.decide`), else None.
    ``sectors`` the CLASSIFIED sectors of the displayed candidates (`classified_sectors`),
    ``unpriced`` `fit_state["unpriced"]`. A holding in the same sector reads "{Sector}: a
    holding in this sector (ANT) couldn't be priced this run, so the sector's weight reads
    low"; a holding whose own sector is unknown reads `sector_unpriced`'s own reason for
    that case (it hits every sector). Then "No {Sector} name here is called as an entry
    until it can be priced." Never raises."""
    try:
        clauses: list = []
        hit: list = []
        every: set = set()
        for sec in sorted({str(s).strip() for s in (sectors or ()) if s is not None}):
            d = sector_unpriced.decide(sec, unpriced, lane="pick")
            if d is None:
                continue
            hit.append(sec)
            every |= {_ticker(t) for t in d["tickers"]}
            if d["all"]:
                clause = _plain(d["reason"])
            else:
                names = ", ".join(sorted({_ticker(t) for t in d["tickers"]}))
                one = len(d["tickers"]) == 1
                clause = (f"{sec}: {'a holding' if one else 'holdings'} in this sector "
                          f"({names}) couldn't be priced this run, so the sector's weight "
                          "reads low")
            if clause not in clauses:
                clauses.append(clause)
        if not hit:
            return None
        names = hit[0] if len(hit) == 1 else ", ".join(hit[:-1]) + " or " + hit[-1]
        until = "it can" if len(every) == 1 else "they can"
        return (f"⚠️ {'; '.join(clauses)}. No {names} name here is called as an entry "
                f"until {until} be priced.")
    except Exception:
        return None


def _and_join(items) -> str:
    t = list(items)
    return t[0] if len(t) == 1 else ", ".join(t[:-1]) + " and " + t[-1]


def not_listed_caption(dropped, unpriced) -> "str | None":
    """The caption for candidates dropped from a redeploy list because they are held, or
    None when nothing was dropped. A dropped name that is in ``unpriced``
    (`fit_state["unpriced"]`, a dict keyed by ticker) reads "X couldn't be priced this
    run, so it dropped out of the book this list was built from, but you hold it"; any
    other held name reads "you already hold X". Several names are joined with "and" and
    the verbs agree. ``unpriced`` None / not a dict treats every dropped name as simply
    held. No dollar sign or bold marker. Never raises."""
    try:
        names = []
        for d in (dropped or ()):
            t = _ticker(d)
            if t and t not in names:
                names.append(t)
        if not names:
            return None
        up_set = ({_ticker(k) for k in unpriced} if isinstance(unpriced, dict) else set())
        up = [t for t in names if t in up_set]
        held = [t for t in names if t not in up_set]
        parts = []
        if up:
            one = len(up) == 1
            parts.append(f"{_and_join(up)} couldn't be priced this run, so "
                         f"{'it' if one else 'they'} dropped out of the book this list was "
                         f"built from, but you hold {'it' if one else 'them'}")
        if held:
            parts.append(f"you already hold {_and_join(held)}")
        return "ℹ️ Not listed: " + "; ".join(parts) + "."
    except Exception:
        return None

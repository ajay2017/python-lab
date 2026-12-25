"""Gate module: the app's DECISION on each 🏆 Portfolio Health improvement line (HealthOtherDimensionCopy
C1, docs/plans/health-decision-lines.md; owner 2026-12-25).

🏆 Health used to print advice strings per dimension ("Reduce high-beta exposure ... or review the
exit advisor for trim candidates") beside 🔗 Risk Analysis's "No beta trim today". Every line is now
the call the app itself makes, RELAYED from the owner of that call and never decided here:

  beta_line(recs, beta_decision)                       Beta / Fragility: the text 🔗 Risk Analysis states
  correlation_line(group_read, add_view, budget, today) Diversification: the group cap + 📈 Grow Today's add pauses
  score_line(port_df, read)                            Signal Integrity: per below-Buy name, 🏠 Act Today's sale
                                                       (`held_sell_relay.decide`), the sector-trim plan, and
                                                       📈 Grow Today's add rule
  spread_line()                                        Sector Balance: no rule anywhere (owner 2026-12-25)
  offline_line(dimension)                              a missing line: "No {noun} decision here: ... couldn't run."
  concentration_withheld(reason)                       the F-383 concentration line, withheld on a changed book
  build(...)                                           {dimension: {"text", "refresh"}} for `compute_health_score`

Health is a DECISION page (A6): on a CHANGED / UNREAD book (`stale_withhold.unread_reason`) every line
that reads 🏠 Home's pre-trade frame is withheld with `stale_withhold.text(reason, noun=...)` and
`refresh` True (the page draws the one 🏠 Home refresh button); an OFFLINE read says the sales could
not be checked. Concentration (F-383, `sector_no_trim.health_line`) reads the page's own frame, so
`build` returns a "concentration" key ONLY when that line is withheld; absent, `portfolio_health`
words it as before.

Thresholds come only from `constants` (COMPOSITE_BUY, COMPOSITE_HOLD); nothing here decides a
threshold. Pure (no streamlit, no I/O, no clock; inputs never mutated; never raises: a failure reads
as the offline line, never an all-clear). Plain text; the app escapes it at the HTML sink.

The C2 call (app.py, 🏆 Health page; lane A), once per render:

    _ph_read = _verified_act_today_read()
    _ph_recs = _get_or_offline(st.session_state, "_risk_advisor_recs_cache")      # None = offline
    _ph_beta_dec = _ra_beta_decision(tuneup_decision.find_beta_rec(_ph_recs), _ph_read)
    _ph_group = group_cap_surfaces.read_from_cache(
        _get_or_offline(st.session_state, "_group_cap_cache"), _today_et(), _coord_epoch())
    _ph_add_view = cluster_watch.add_blocks_from_cache(
        _get_or_offline(st.session_state, "_corr_add_blocks_cache"), _today_et(), _coord_epoch())
    _ph_lines = health_decisions.build(
        recs=_ph_recs, beta_decision=_ph_beta_dec, group_read=_ph_group, add_view=_ph_add_view,
        budget=_get_or_offline(st.session_state, "_new_position_budget_cache"),
        today=_today_et(), read=_ph_read, allocs=_budget_strict_allocations(),
        port_df=st.session_state.get("_port_df_enriched"))     # = `_ph_pdf`, the frame the Health
                                                               # block's compute_health_score gets
    portfolio_health.compute_health_score(..., decision_lines=_ph_lines)

`allocs=_budget_strict_allocations()` (ClusterWeightUncapped C5c-3) lets the group line state no room
number that a buy email written after 🏠 Home's last check may have used.

`recs` must be the UNSTRIPPED `_risk_advisor_recs_cache` list (the G-01 hold names come from the raw
beta rec). Each improvement then carries `refresh` (True when its line is a withheld one): draw
`_render_stale_refresh("ph_imp")` when any does. The Home publish of `_corr_add_blocks_cache`
(app.py ~11257) must pass `corr_coverage=_corr_cov`, the SAME object Grow Today gets
(`corr_coverage = _corr_cov` at app.py ~9901 on the memo-HIT path and ~10406 on the MISS build);
C2 must confirm `_corr_cov` is in scope at the publish on the HIT path. `port_df` must be the frame
the 🏆 Health block's `compute_health_score(port_df=...)` call gets (`_ph_pdf`, the session's
`_port_df_enriched`, at app.py ~28720 / ~28733), so the sub-score and the lines read one frame.
"""
from __future__ import annotations

import math

from stock_analyzer import (
    act_sell_cover,
    cluster_watch,
    held_sell_relay,
    risk_card_decision,
    sector_cap_cover,
    sell_card_owner,
    stale_withhold,
    tuneup_decision,
)
from stock_analyzer.constants import COMPOSITE_BUY, COMPOSITE_HOLD
from stock_analyzer.portfolio_health import below_buy_lists

# The noun each dimension's "No {noun} decision here" line uses.
_NOUN = {
    "concentration": "concentration",
    "sector_balance": "sector-spread",
    "diversification": "correlation",
    "factor_exposure": "beta",
    "signal_integrity": "score",
}

SPREAD_TEXT = ("No sector-spread trade: neither 📈 Grow Today (the app's buys) nor 🏠 Act Today "
               "(its sales) has a rule on how many sectors you hold.")
BETA_F3_TAIL = (" Portfolio beta couldn't be measured in 🏠 Home's last build, so there is no beta "
                "add decision here.")
BETA_F4_TAIL = (" The risk cards couldn't be built from 🏠 Home's last check, so there is no beta "
                "add decision here.")
SCORE_S0_TEXT = "No score decision here: your holdings' scores couldn't be read."
PAUSE_P2_TEXT = "📈 Grow Today holds every add until the correlation check can run."
PAUSE_P3_TEXT = "No add is paused for correlation today."
PAUSE_P5_TEXT = "No correlation add-pause decision today: the check didn't complete."


def _line(text, refresh=False) -> dict:
    return {"text": text, "refresh": refresh is True}


def _join(names) -> str:
    """"A" / "A and B" / "A, B and C", in the order given."""
    n = [str(x) for x in names]
    if len(n) < 2:
        return "".join(n)
    return ", ".join(n[:-1]) + " and " + n[-1]


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _str_or_none(v):
    return v if isinstance(v, str) and v.strip() else None


def offline_line(dimension) -> dict:
    """The line for a dimension whose decision wasn't supplied or couldn't be built:
    "No {noun} decision here: this check couldn't run." (no refresh: nothing a button fixes).
    An unknown dimension reads "No decision here: this check couldn't run." Never raises."""
    try:
        noun = _NOUN.get(dimension) if isinstance(dimension, str) else None
    except Exception:
        noun = None
    if noun:
        return _line(f"No {noun} decision here: this check couldn't run.")
    return _line("No decision here: this check couldn't run.")


def concentration_withheld(reason) -> dict:
    """The F-383 concentration line withheld on a changed / unread book (it reads 🏠 Home's
    pre-trade frame): `stale_withhold.text(reason, noun="concentration")`, refresh True. A reason
    other than "changed" / "unread" reads as "changed" (fail closed). Never raises."""
    r = stale_withhold.withheld_reason(reason) or stale_withhold.CHANGED
    return _line(stale_withhold.text(r, noun="concentration"), True)


def spread_line() -> dict:
    """Sector Balance: the app has no sector-spread rule (owner 2026-12-25), so it states that."""
    return _line(SPREAD_TEXT)


# ── Beta / Fragility ─────────────────────────────────────────────────────────

def _beta_dec(beta_decision) -> dict:
    ok = (isinstance(beta_decision, dict) and _str_or_none(beta_decision.get("text")) is not None)
    if ok:
        return beta_decision
    return {"state": tuneup_decision.STATE_UNCHECKED, "reason": "error",
            "text": tuneup_decision.UNCHECKED_ERROR_TEXT, "names": ()}


def beta_line(recs, beta_decision) -> dict:
    """The beta decision 🔗 Risk Analysis states, as {"text", "refresh"}. `recs` = the raw
    `_risk_advisor_recs_cache` list (None = the cards couldn't be built); `beta_decision` =
    `tuneup_decision.decide(...)` (the app's `_ra_beta_decision`).

      F1  a HIGH / MEDIUM beta rec: `beta_card_view(rec, dec)["decision"]` + its `hold_line`
          (the names 📈 Grow Today adds nothing to). No margin-call line (that is leverage).
      F2  an `ok_beta` rec: `risk_card_decision.ok_caption(ok_rec, beta_decision=dec)`.
      F3  recs is a list with neither (beta unmeasured): the decision text + a "no beta add
          decision here" tail; never "no adds held" (G-06 holds high-beta adds as BETA_UNKNOWN).
      F4  recs None: the decision text + the cards-couldn't-be-built tail.
    An unread decision (the book changed after 🏠 Home's check) stands alone, refresh True."""
    try:
        dec = _beta_dec(beta_decision)
        unread = dec.get("state") == tuneup_decision.STATE_UNREAD
        if isinstance(recs, (list, tuple)):
            rec = tuneup_decision.find_beta_rec(recs)
            if rec is not None:
                v = tuneup_decision.beta_card_view(rec, dec)
                text = v["decision"]
                hold = _str_or_none(v.get("hold_line"))
                if hold:
                    text += " " + hold
                return _line(text, v.get("refresh") is True)
            ok_rec = next((r for r in recs if isinstance(r, dict) and r.get("type") == "ok_beta"),
                          None)
            if ok_rec is not None:
                cap = risk_card_decision.ok_caption(ok_rec, beta_decision=dec)
                if _str_or_none(cap) is not None:
                    return _line(cap, unread)
                return offline_line("factor_exposure")
            tail = BETA_F3_TAIL
        else:
            tail = BETA_F4_TAIL
        if unread:
            return _line(dec["text"], True)
        return _line(dec["text"] + tail)
    except Exception:
        return offline_line("factor_exposure")


# ── Diversification ──────────────────────────────────────────────────────────

def _why(reason, default) -> str:
    r = _str_or_none(reason)
    if r is None:
        return default
    r = r.strip()
    return r[:-1] if r.endswith(".") else r


def _group_part(group_read, budget, today, allocs=cluster_watch.ALLOCS_NOT_PASSED) -> str:
    """The group cap's decision: `cluster_watch.group_line` verbatim for a readable read, and also
    for Home's OWN unread read (a non-blank reason that isn't the "Home isn't loaded" one: Grow
    Today really does hold every buy and add then). A stale-cache read (Home's not-loaded reason)
    or a malformed one says no group-cap decision here and why."""
    from stock_analyzer import budget_view            # lazy: budget_view imports a wide set
    state = group_read.get("state") if isinstance(group_read, dict) else None
    if state in ("ok", "not_applicable"):
        return cluster_watch.group_line(group_read, budget, today, allocs=allocs)
    reason = group_read.get("reason") if isinstance(group_read, dict) else None
    if (state == "unread" and _str_or_none(reason) is not None
            and reason != budget_view.HOME_NOT_LOADED_WHY):
        return cluster_watch.group_line(group_read, budget, today, allocs=allocs)
    why = _why(reason, "the group check didn't complete")
    return f"No group-cap decision here: {why}."


def _entry_names(block_map) -> list:
    """Upper-cased keys of an add-pause map whose entries are dicts; raises on a malformed map."""
    if not isinstance(block_map, dict):
        raise TypeError("add-pause map unreadable")
    out = []
    for k, v in block_map.items():
        if not isinstance(v, dict):
            raise TypeError("add-pause entry unreadable")
        n = _norm(k)
        if n:
            out.append(n)
    return out


def _pause_part(add_view) -> str:
    """P1-P5: today's G-25 / G-26 add pauses from `cluster_watch.add_blocks_from_cache`."""
    if not isinstance(add_view, dict):
        return PAUSE_P5_TEXT
    state = add_view.get("state")
    if state == "unread":
        why = _why(add_view.get("reason"), "the check didn't complete")
        return f"No correlation add-pause decision today: {why}."
    if state != "ok" or "cluster" not in add_view or "pair" not in add_view:
        return PAUSE_P5_TEXT
    cm, pm = add_view["cluster"], add_view["pair"]
    if cm is None or pm is None:
        return PAUSE_P2_TEXT
    entries = sorted(set(_entry_names(cm)) | set(_entry_names(pm)))
    left_raw = add_view.get("left_out")
    if not isinstance(left_raw, list):
        # left_out unknown (an old-shape entry): the map entries are still paused, and P4 makes no
        # "no other add" claim; anything that says none is paused needs left_out known.
        if entries:
            return f"📈 Grow Today pauses adds on {_join(entries)} for correlation today."
        return PAUSE_P5_TEXT
    left = sorted({_norm(x.get("ticker")) for x in left_raw
                   if isinstance(x, dict) and _norm(x.get("ticker"))})
    if entries:
        names = sorted(set(entries) | set(left))
        return f"📈 Grow Today pauses adds on {_join(names)} for correlation today."
    if left:
        its = "its" if len(left) == 1 else "their"
        return (f"📈 Grow Today holds adds on {_join(left)} until {its} correlation with your "
                "other holdings can be measured; no other add is paused for correlation today.")
    return PAUSE_P3_TEXT


def correlation_line(group_read, add_view, budget=None, today=None,
                     allocs=cluster_watch.ALLOCS_NOT_PASSED) -> dict:
    """Diversification: the group cap's decision (`cluster_watch.group_line` verbatim when the read
    is readable) then one add-pause sentence from 🏠 Home's G-25 / G-26 maps and the holdings left
    out of the correlation read. No sale on correlation, by policy. `refresh` False (the texts name
    🏠 Home already). Never raises."""
    try:
        try:
            pause = _pause_part(add_view)
        except Exception:
            pause = PAUSE_P5_TEXT
        return _line(f"{_group_part(group_read, budget, today, allocs)} {pause}")
    except Exception:
        return offline_line("diversification")


# ── Signal Integrity ─────────────────────────────────────────────────────────

def _rows_by_ticker(port_df) -> dict:
    """{TICKER: (score float | None, signal | None)} from the first row of each ticker."""
    out: dict = {}
    sig_col = "Signal" if "Signal" in port_df.columns else None
    signals = port_df[sig_col].tolist() if sig_col else [None] * len(port_df)
    for t, sc, sg in zip(port_df["Ticker"].tolist(), port_df["Score"].tolist(), signals):
        n = _norm(t)
        if not n or n in out:
            continue
        try:
            f = float(sc)
            f = f if math.isfinite(f) else None
        except (TypeError, ValueError):
            f = None
        out[n] = (f, sg)
    return out


def sector_trim_plans(view, cover) -> list:
    """[{"sector", "names", "sized", "readable", "members"}] for every sector Hard Cap card in
    today's Act Today view (`view["active"]` items' `risk_flags` of `rec_type`
    "sector_concentration"), each read by `sector_cap_cover.plan_rows(flag, cover)`: the names
    🏠 Home's 🔎 Rebalance plan renders (the greedy allocation's rows, not the whole ranked list;
    none when today's exits cover the trim). A flag that can't be read has `readable` False."""
    plans = []
    active = view.get("active") if isinstance(view, dict) else None
    for it in (active if isinstance(active, list) else []):
        flags = it.get("risk_flags") if isinstance(it, dict) else None
        for f in (flags if isinstance(flags, list) else []):
            if not (isinstance(f, dict) and f.get("rec_type") == "sector_concentration"):
                continue
            pr = sector_cap_cover.plan_rows(f, cover)
            sector = str(f.get("sector") or "").strip() or "sector"
            plans.append({"sector": sector, **pr})
    return plans


def _book_state(read):
    book = read.get("book") if isinstance(read, dict) else None
    st = book.get("state") if isinstance(book, dict) else None
    return st if st in (stale_withhold.CURRENT, stale_withhold.CHANGED, stale_withhold.UNREAD,
                        stale_withhold.OFFLINE) else None


def _add_sentence(below, unscored) -> str:
    targets = []
    if below:
        targets.append(_join(below))
    if unscored:
        targets.append(f"{_join(unscored)} (no score)")
    return (f"📈 Grow Today adds nothing to {' or to '.join(targets)}: it adds only to a holding "
            f"scored {COMPOSITE_BUY} or higher.")


def score_line(port_df, read) -> dict:
    """Signal Integrity: what the app does about the holdings scored under `COMPOSITE_BUY`.

    `port_df` = the frame `compute_health_score` scores (`Ticker`, `Score`, `Signal`); `read` = the
    verified Act Today read (`_verified_act_today_read()`). The below-Buy / unscored lists come from
    `portfolio_health.below_buy_lists` (the same comparison the sub-score uses).

      S0  lists unreadable -> "No score decision here: your holdings' scores couldn't be read."
      a CHANGED / UNREAD book -> `stale_withhold.text(reason, noun="sale")`, refresh True, alone
      an OFFLINE / missing read, or a CURRENT one whose Act Today view is offline -> the offline
          text, refresh False, alone
      S1  CURRENT, nothing below and nothing unscored -> "No sale for score today: every holding
          scores {COMPOSITE_BUY} or higher, the score 📈 Grow Today's adds need."
      otherwise, per below-Buy AND unscored name `held_sell_relay.decide` (exits and trims worded
      apart; a conditional sale; "No decision on ..." relayed as the relay words it), the names
      🏠 Home's 🔎 Rebalance plan actually trims (`sector_cap_cover.plan_rows`; a plan that can't be
      read says "No decision" for the sector's below-Buy names), the Hold-zone sentence, and last
      the add sentence. A below-Buy name that is not in the plan reads its own state."""
    try:
        lists = below_buy_lists(port_df)
        if lists is None:
            return _line(SCORE_S0_TEXT)
        below, unscored = lists
        reason = stale_withhold.unread_reason(read)
        if reason is not None:
            return _line(stale_withhold.text(reason, noun="sale"), True)
        view = read.get("view") if isinstance(read, dict) else None
        cover = act_sell_cover.view_sell_cover(view)
        if _book_state(read) != stale_withhold.CURRENT or cover is None:
            return _line(stale_withhold.text("offline", noun="sale"))
        if not below and not unscored:
            return _line(f"No sale for score today: every holding scores {COMPOSITE_BUY} or "
                         "higher, the score 📈 Grow Today's adds need.")

        rows = _rows_by_ticker(port_df)
        plans = sector_trim_plans(view, cover)
        exits, trims, unknown, cond, nodec, nosell = [], [], [], [], [], []
        below_nodec = False
        refresh = False
        for t in below + unscored:
            score, signal = rows.get(t, (None, None))
            r = held_sell_relay.decide(read, t, signal)
            st = r.get("state")
            refresh = refresh or r.get("refresh") is True
            if st == held_sell_relay.SELLS:
                entry = act_sell_cover.cover_for(cover, t)
                if entry is None:
                    unknown.append(t)
                elif entry.get("exit") is True:
                    exits.append(t)
                else:
                    trims.append(t)
            elif st == held_sell_relay.CONDITIONAL:
                cond.append(t)
            elif st == held_sell_relay.NO_SELL:
                nosell.append((t, score, signal, r))
            else:
                nodec.append(_str_or_none(r.get("text")) or f"No decision on {t}.")
                below_nodec = below_nodec or t in below

        plan_sentences, in_plan, unsure_all = [], set(), set()
        own_sale = set(trims) | set(unknown)
        for pl in plans:
            if not pl["readable"]:
                unsure = [t for t in below if t not in exits
                          and (pl["members"] is None or t in pl["members"])]
                if unsure:
                    unsure_all.update(unsure)
                    plan_sentences.append(
                        f"No decision on whether 🏠 Act Today's {pl['sector']} trim plan trims "
                        f"{_join(unsure)}: the plan couldn't be read.")
                continue
            hit = [t for t in below if t in pl["names"] and t not in exits]
            if not hit:
                continue
            in_plan.update(hit)
            if pl["sized"]:
                sent = (f"🏠 Act Today's {pl['sector']} trim plan sells part or all of {_join(hit)} "
                        "today, lowest score first (the 🔎 Rebalance plan on 🏠 Home sizes each).")
            else:
                sent = (f"🏠 Act Today's {pl['sector']} trim plan lists {_join(hit)} to trim first, "
                        "lowest score first; its size couldn't be computed.")
            dbl = [t for t in hit if t in own_sale]
            if dbl:
                _has = "has its own sale" if len(dbl) == 1 else "have their own sales"
                sent += (f" For {_join(dbl)}, which also {_has} above, sell the larger "
                         "of the two amounts, not the two added together.")
            plan_sentences.append(sent)

        hold_zone, other = [], []
        for t, score, signal, r in nosell:
            if t not in below or t in in_plan or t in unsure_all:
                continue                  # an unscored name with no sale says nothing more; a plan name is stated
            if (score is not None and score >= COMPOSITE_HOLD
                    and not sell_card_owner.is_sell_signal(signal)):
                hold_zone.append(t)
            else:
                other.append(_str_or_none(r.get("text")) or f"No decision on {t}.")

        parts = []
        if not below:
            parts.append(f"No sale for score on a scored holding: every one scores {COMPOSITE_BUY} "
                         "or higher, the score 📈 Grow Today's adds need.")
        clauses = []
        if exits:
            clauses.append(f"exits {_join(exits)}")
        if trims:
            clauses.append(f"trims {_join(trims)}")
        if unknown:
            clauses.append(f"has a sale on {_join(unknown)} (🏠 Home states its size)")
        if clauses:
            parts.append("🏠 Act Today " + " and ".join(clauses) + " today.")
        if cond:
            parts.append(f"🏠 Act Today has a conditional sale on {_join(cond)} "
                         "(🏠 Home states the condition).")
        parts.extend(nodec)
        parts.extend(plan_sentences)
        below_acted = bool(any(t in below for t in exits + trims + unknown + cond) or in_plan
                           or unsure_all or below_nodec)
        if below and not below_acted:
            parts.append(f"🏠 Act Today sells none of {_join(below)} today.")
        if hold_zone:
            one = len(hold_zone) == 1
            parts.append(f"No sale for score on {_join(hold_zone)}: {'it scores' if one else 'they score'} "
                         f"from {COMPOSITE_HOLD} to under {COMPOSITE_BUY}, above the {COMPOSITE_HOLD} "
                         "line where 🏠 Act Today's Sell-signal trim starts.")
        parts.extend(other)
        parts.append(_add_sentence(below, unscored))
        return _line(" ".join(parts), refresh)
    except Exception:
        return offline_line("signal_integrity")


# ── assembly ─────────────────────────────────────────────────────────────────

def build(*, recs, beta_decision, group_read, add_view, budget, today, read, port_df,
          allocs=cluster_watch.ALLOCS_NOT_PASSED) -> dict:
    """{dimension: {"text", "refresh"}} for `portfolio_health.compute_health_score(decision_lines=)`:
    keys sector_balance, diversification, factor_exposure, signal_integrity always, and
    "concentration" ONLY when the book is CHANGED / UNREAD (the F-383 line reads 🏠 Home's
    pre-trade frame, so it is withheld). See the module doc for the exact C2 call and the cache
    each argument comes from.

    On a CHANGED / UNREAD verified read (`stale_withhold.unread_reason(read)`) the beta, correlation
    and score lines are the withheld "No {beta|correlation|sale} decision" text with refresh True;
    sector spread, which no book change can alter, stays the "no rule" line. Each dimension is
    built independently: one that raises reads `offline_line`. Never raises."""
    out: dict = {}
    try:
        reason = stale_withhold.unread_reason(read)
    except Exception:
        reason = stale_withhold.CHANGED
    for key, make in (
        ("sector_balance", lambda: spread_line()),
        ("factor_exposure", lambda: (_line(stale_withhold.text(reason, noun="beta"), True)
                                     if reason else beta_line(recs, beta_decision))),
        ("diversification", lambda: (_line(stale_withhold.text(reason, noun="correlation"), True)
                                     if reason
                                     else correlation_line(group_read, add_view, budget, today,
                                                           allocs))),
        ("signal_integrity", lambda: score_line(port_df, read)),
    ):
        try:
            out[key] = make()
        except Exception:
            out[key] = offline_line(key)
    if reason:
        try:
            out["concentration"] = concentration_withheld(reason)
        except Exception:
            out["concentration"] = offline_line("concentration")
    return out

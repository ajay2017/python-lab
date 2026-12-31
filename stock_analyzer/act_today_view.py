"""
Single source of truth for "how many Act Today items are there right now" —
every render surface (🏠 Home's subheader badge / Today's Actions chip /
section header/cards, 🧾 Summary's pill / bucket chips) must read this one
function instead of computing its own answer.

Two bugs this closes (2026-10-06, planner-designed):

1. A crashed Daily Brief build falls back to a minimal
   ``{"act_today": [], ...}`` dict (never ``None``), so a naive
   ``len(act_today) == 0`` check reads as a calm, checked "nothing to act on"
   — a false all-clear. Act Today was never actually evaluated that run.
   ``act_today_view`` makes that distinction explicit via a three-state
   ``state`` field (``"offline"`` vs ``"clear"`` vs ``"act"``) and an
   ``n_active`` that is ``None`` (never ``0``) whenever the Brief wasn't
   built — ``0`` means "checked, nothing active"; ``None`` means "not
   checked at all".

2. Home and Summary previously counted "Act Today" differently: Home
   demotes a stop-breach card out of the active count once live price has
   recovered back above the stop (``stock_analyzer.util.stop_recovery_state``,
   compared against ``STOP_RECOVERY_MARGIN_PCT``), while Summary counted the
   raw ``decision_bucket.split_defensive(...)["act"]`` length directly,
   never demoting. Per owner decision, every surface now unifies on Home's
   stricter, post-demotion definition — Summary's count may now drop on a day
   with a recovered breach, and that is intended.

Pure logic — no Streamlit / no I/O. ``app.py`` must contain no direct call to
``decision_bucket.split_defensive`` outside this module (mechanically tested
in ``tests/test_act_today_view.py``); every count surface routes through here
instead, so the two pages can no longer drift apart.
"""

import pandas as pd

from stock_analyzer import act_name_collapse
from stock_analyzer import act_sell_cover
from stock_analyzer import breach_recovery
from stock_analyzer import breach_retime
from stock_analyzer import decision_bucket
from stock_analyzer import macro_affected
from stock_analyzer import session_phase
from stock_analyzer.macro_release import refresh_macro_card
from stock_analyzer.stop_price_dispute import (
    RECORD_KEY as STOP_DISPUTE_KEY, REPEAT_KEY as STOP_DISPUTE_REPEAT_KEY, VIEW_STATE as DISPUTED_STATE)
from stock_analyzer.util import stop_recovery_state


# ── The offline Brief stub, made identifiable (2026-10-11 audit B-H2) ──────
#
# Bug 1 above was closed by reading the separate ``_daily_brief_offline``
# session FLAG. The stub dict itself carried nothing that said "I am offline",
# so any path that served it while that flag read False turned it straight
# back into a false all-clear. Brief Lock was such a path: the Lock button was
# disabled only when the brief was ``None`` -- but the crash path has already
# swapped ``None`` for this stub by then, so Lock was clickable on an offline
# Brief. The next render served the locked stub, took the success branch, set
# the flag False, and Home's pointer read "Nothing to act on today" with every
# protective veto gone for the rest of the trading day.
#
# The fix is layered so no single check is load-bearing:
#   1. the stub carries an explicit marker (``offline_brief_stub``);
#   2. ``act_today_view`` treats a marked brief as offline EVEN IF the flag
#      says otherwise -- so no path, present or future, can make it read clear;
#   3. (Brief Lock, the path that laundered the stub, was retired 2026-11-27;
#      no snapshot of the Brief is stored or served any more.)
OFFLINE_BRIEF_MARKER = "_brief_offline_stub"


def offline_brief_stub() -> dict:
    """The minimal Brief served when ``build_daily_briefing()`` raised.

    Same keys downstream code reads (so nothing crashes on a missing key),
    plus the marker. The single place this shape is built -- ``app.py`` must
    not construct the stub inline (pinned in tests/test_act_today_view.py).
    """
    return {
        "act_today": [],
        "review_list": [],
        "grow_today": {},
        OFFLINE_BRIEF_MARKER: True,
    }


def is_offline_brief(brief) -> bool:
    """True only for a brief built by ``offline_brief_stub``.

    Compared with ``is True``, not truthiness, so a real brief that happened
    to carry some unrelated value under this key cannot read as offline.
    """
    return isinstance(brief, dict) and brief.get(OFFLINE_BRIEF_MARKER) is True


def _dispute_holds(record, now) -> bool:
    """True when a dispute record still holds at `now`: it is a dict and `now` is None (no
    clock) or reads the OPEN phase of the session the record was built in (`today`). Never
    raises."""
    try:
        if not isinstance(record, dict):
            return False
        rep = record.get(STOP_DISPUTE_REPEAT_KEY)
        if isinstance(rep, dict) and rep.get("demotable") is True:
            # DisputeGraceRepeats (D-1): a day-2 sale decided on the close the stop rule checks, with
            # the live price not in dispute, is demoted on a recovery exactly like an undisputed
            # close breach.
            return False
        if now is None:
            return True
        ph = session_phase.phase(now)
        sess = ph.get("session")
        return (ph["phase"] == session_phase.OPEN and sess is not None
                and sess.isoformat() == record.get("today"))
    except Exception:
        return False


def act_today_view(
    daily_brief: dict | None,
    brief_offline: bool,
    port_df_enriched,
    live_prices: dict | None,
    margin_pct: float,
    now=None,
) -> dict:
    """Return the single canonical Act Today read for this render.

    Parameters
    ----------
    daily_brief : the Brief dict (``{"act_today": [...], "review_list": [...],
        ...}``) or ``None``.
    brief_offline : the ``_daily_brief_offline`` session flag — True whenever
        the most recent ``build_daily_briefing()`` call raised.
    port_df_enriched : the live-price-rebuilt portfolio DataFrame (
        ``st.session_state["_port_df_enriched"]``), or ``None``/empty.
    live_prices : ``st.session_state["_live_prices"]`` map, or ``None``.
    margin_pct : the stop-recovery buffer (``STOP_RECOVERY_MARGIN_PCT`` from
        ``constants.py`` — caller imports and passes it; this module never
        hardcodes a threshold).
    now : the clock (aware ET datetime) or ``None``. A stop-breach card's timing
        wording is re-decided at it (BreachTimingMemoAfterClose), and a released
        macro card's wording swapped; ``None`` leaves the memoized wording as built.

    Returns
    -------
    dict with keys:
      state     : "offline" | "clear" | "act"
      active    : list of items still counted as Act Today (post-demotion)
      resolved  : stop_breach items demoted because live price has recovered (a stop_breach card
                  carrying a price-dispute record, `stop_price_dispute.RECORD_KEY`, is never
                  demoted while its build session is open or `now` is None (except a day-2 sale on the
                  close the stop rule checks with an undisputed live price, which demotes as usual); its `_breach_state`
                  is then "disputed")
      aware     : the Monitoring / Awareness bucket (unaffected by demotion)
      n_active  : int, or None when state == "offline" (NOT checked this run
                  — never 0, which would mean "checked, nothing active")
      recovery_unchecked : sorted tickers whose breach was demoted but whose other
                  per-name calls (the Brief's breach alternates) couldn't be read
                  (BriefBreachRestore); [] when offline or nothing is unchecked
      restored  : sorted tickers whose breach was demoted AND whose suppressed per-name
                  cards were restored into `active` / `aware` (each carries
                  `_restored_after_recovery`); [] when offline or nothing restored
      collapsed : risk-off cards folded into a same-name sale (R4 C3,
                  `act_name_collapse`); the host item in `active` carries
                  `risk_off_rider`. [] when nothing folded (the offline stub omits it)
    """
    # is_offline_brief: the B-H2 backstop. A marked stub is offline even when
    # the flag reads False -- the flag is exactly what a laundering path flips.
    if brief_offline or daily_brief is None or is_offline_brief(daily_brief):
        return {
            "state": "offline",
            "active": [],
            "resolved": [],
            "aware": [],
            "n_active": None,
            "recovery_unchecked": [],
            "restored": [],
        }

    split = decision_bucket.split_defensive(
        daily_brief.get("act_today"), daily_brief.get("review_list")
    )

    lp = live_prices if isinstance(live_prices, dict) else {}
    pe = port_df_enriched

    def _demote(items):
        """Split an Act bucket into (still active, demoted-to-resolved) by live gap."""
        active: list[dict] = []
        resolved: list[dict] = []
        for item in items:
            if item.get("kind") == "stop_breach":
                ticker = str(item.get("ticker", "")).upper()
                gap: float | None = None
                stop_px: float | None = None
                if pe is not None and not pe.empty:
                    if "Gap to Stop (%)" in pe.columns:
                        row = pe[pe["Ticker"].astype(str).str.upper() == ticker]
                        if not row.empty:
                            g = row["Gap to Stop (%)"].iloc[0]
                            gap = float(g) if pd.notna(g) else None
                            if "Stop" in row.columns:
                                s = row["Stop"].iloc[0]
                                stop_px = float(s) if pd.notna(s) else None
                state = stop_recovery_state(gap, margin_pct)
                # XcheckStraddleStop (S2b): a card built on a price dispute is judged on the close
                # (or waits for today's close), never on the disputed live price: never demoted
                # while the session it was built in is still open (or when no clock is given). A
                # stale in-session Brief served after the close, or in a later session, demotes as
                # before.
                if _dispute_holds(item.get(STOP_DISPUTE_KEY), now):
                    state = DISPUTED_STATE
                lp_entry = lp.get(ticker)
                item_copy = dict(item)
                item_copy["_breach_state"] = state
                item_copy["_live_gap"] = gap
                item_copy["_live_px"] = lp_entry.get("price") if isinstance(lp_entry, dict) else None
                item_copy["_live_stop"] = stop_px
                if state == "recovered":
                    resolved.append(item_copy)
                else:
                    active.append(item_copy)
            else:
                active.append(item)
        return active, resolved

    active, resolved = _demote(split["act"])

    # BriefBreachRestore: a recovered breach hid that name's other per-name calls at
    # build time; restore them from the Brief's counterfactual alternates (read ONLY
    # here, for a ticker whose breach was demoted just now). Re-split with the resolved
    # breach items removed so the reconciler never folds a restored note onto a demoted
    # copy. `resolved` stays from the first pass; the still-breached names are
    # re-demoted identically. None = a legacy Brief or nothing resolved: unchanged.
    aug = breach_recovery.augment(
        daily_brief,
        {str(i.get("ticker", "")).strip().upper() for i in resolved} - {""},
    )
    aware = split["aware"]
    if aug is not None and aug["act"] is not None:
        split2 = decision_bucket.split_defensive(aug["act"], aug["review"])
        active, _ = _demote(split2["act"])
        aware = split2["aware"]

    # B2 C2 (MacroAff leg 2): the macro cards were worded at build, when a breach that has since
    # recovered still counted as a sale. Re-read their "Affected" text and the pre-event trim's
    # "Not T: ... sells all of it" against the post-demotion Act bucket. Wording only: the pick
    # is never re-made mid-day (owner Q2, 2026-11-26). Nothing resolved = the build's text.
    if resolved:
        _vc = act_sell_cover.sell_cover_summary(active, [])
        active = macro_affected.refresh_after_recovery(active, resolved, _vc)
        aware = macro_affected.refresh_after_recovery(aware, resolved, _vc)

    # Same-day macro release passed -> swap the pre-release wording here, once,
    # for every consumer of the view (the Brief is memoized, so the build can't).
    # A stop-breach card's WHEN words are re-decided at the same clock (BreachTimingMemoAfterClose).
    if now is not None:
        active = breach_retime.retime_cards(active, pe, now)
        active = [refresh_macro_card(i, now) for i in active]
        aware = [refresh_macro_card(i, now) for i in aware]

    # R4 C3 (ActCountTwoCardsOneSale): a risk-off trim covered by a same-name sale folds
    # into that sale as a rider, so one name is one card and one count. View level only:
    # `daily_brief["act_today"]` (the RISK_OFF exit_signals capture, the judgment opinions,
    # the email) is never touched; `collapsed` lists what was folded away.
    _col = act_name_collapse.collapse(active)
    active, collapsed = _col["active"], _col["collapsed"]

    n_active = len(active)
    return {
        "state": "act" if n_active > 0 else "clear",
        "active": active,
        "resolved": resolved,
        "aware": aware,
        "n_active": n_active,
        "collapsed": collapsed,
        "recovery_unchecked": aug["unchecked"] if aug else [],
        "restored": aug["restored"] if aug else [],
    }

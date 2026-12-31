"""
Email delivery for the protective-alert cron (exit-discipline Phase 3).

Resend HTTP API (no SMTP — works cleanly from GitHub Actions with a single API
key). Pure: takes the alert payload + creds as arguments, returns a bool; no
Streamlit, no global config. `render_alert_email` builds the subject + HTML body
from the engine's normalised alert list.
"""

from __future__ import annotations

import html as _html
import math
import re

import requests

from stock_analyzer.constants import (
    NET_CAPITAL_BROKER_GAP_NOTE_PCT,
    NET_CAPITAL_POSITION_CAP_PCT,
    SINGLE_NAME_CEILING,
)
from stock_analyzer import broker_frame, budget_room, cash_as_of, grow_rr_note, hold_reasons, leverage_limits
from stock_analyzer import debrief_standing as _ds
from stock_analyzer import email_day_call, morning_email, pick_order, watchlist_card_call
from stock_analyzer.entry_eligibility import email_footer_lines
from stock_analyzer.risk import capital_equivalent_risk
from stock_analyzer.score_text import composite_score_text
from stock_analyzer.sizing_path import room_note as _room_note
from stock_analyzer.trade_economics import entry_tier
from stock_analyzer.text_fmt import share_word

_RESEND_ENDPOINT = "https://api.resend.com/emails"


def _fmt_built_at(built_at) -> str:
    """Readable ET build stamp for email headers, e.g. 'Oct 16, 2026 · 9:48 AM'.

    The value is already ET, so it is never timezone-converted. Display only:
    on ANY parse failure (None, garbage) falls back to the old raw
    ``str(built_at)[:19]`` so a header can never crash an email render.
    """
    try:
        from datetime import date, datetime
        if isinstance(built_at, date) and not isinstance(built_at, datetime):
            return f"{built_at.strftime('%b')} {built_at.day}, {built_at.year}"
        if not isinstance(built_at, datetime) and ":" not in str(built_at):
            # Date-only (some lanes pass today_str): never invent a 12:00 AM time.
            d = date.fromisoformat(str(built_at).strip())
            return f"{d.strftime('%b')} {d.day}, {d.year}"
        dt = built_at if isinstance(built_at, datetime) else datetime.fromisoformat(str(built_at))
        hour = dt.hour % 12 or 12
        return (f"{dt.strftime('%b')} {dt.day}, {dt.year} · "
                f"{hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}")
    except Exception:
        return str(built_at)[:19]


_NOTE_STYLE = 'style="color:#94a3b8;font-size:11px;margin-top:3px"'


def _budget_notes(sz: dict, budget: "dict | None" = None, is_pick: bool = True) -> str:
    """Daily new-position budget markers (docs/plans/daily-new-position-budget.md)
    on a sizing dict, rendered with hold_reasons' wording -- never new text here.
    "" when the sizing carries no budget marker. `budget` is run_daily_budget's
    flat dict; only its state matters here (a called account reads differently
    from a used-up budget)."""
    if not isinstance(sz, dict):
        return ""
    called = isinstance(budget, dict) and budget.get("state") == "called"
    texts = []
    _room = hold_reasons.room_note_from_sizing(sz)
    if sz.get("budget_room_capped") and _room:
        # ClusterWeightUncapped C5a: the sector / group room cut it, not what's left of the day budget.
        texts.append(_room)
    elif sz.get("budget_capped"):
        _n = int(sz["shares"]) if sz.get("shares") else "?"
        _m = (int(sz["budget_uncapped_shares"])
              if sz.get("budget_uncapped_shares") is not None else "?")
        if sz.get("budget_leverage_capped"):
            # LeverageLimits B: the leverage room cut it, not what's left of the day budget.
            texts.append(hold_reasons.budget_note(hold_reasons.BUDGET_LEVERAGE_CAPPED, {
                "n": _n, "m": _m, "limit": sz.get("budget_leverage_max")}))
        else:
            texts.append(hold_reasons.budget_note(
                hold_reasons.BUDGET_PARTIAL, {"n": _n, "m": _m}))
    if sz.get("budget_reserved"):
        texts.append(hold_reasons.budget_note(hold_reasons.BUDGET_RESERVED))
    if sz.get("budget_leverage_held"):
        # The leverage limit held the size; reads as leverage, never as net capital at or
        # below zero (the sizing carries the reason; same context as budget_view.card_note).
        texts.append(hold_reasons.budget_note(
            hold_reasons.BUDGET_LEVERAGE_HELD,
            {"why": sz.get("budget_reason"), "kind": sz.get("budget_leverage_by"),
             "limit": sz.get("budget_leverage_max"), "n": sz.get("budget_floor_shares"),
             "m": sz.get("budget_full_shares")}))
    elif sz.get("budget_room_held") and _room:
        # ClusterWeightUncapped C5a: the sector / group room held it, never "budget used up".
        texts.append(_room)
    elif sz.get("budget_released"):
        # BuyWindowSplit 1b: defensive -- cron leaves a released name out of emails, but a
        # render must never call an owner-released size "budget used up".
        texts.append(hold_reasons.budget_note(hold_reasons.BUDGET_EXHAUSTED, {
            "released": True,
            "clock": budget_room.released_clock(sz.get("budget_released_at"))}))
    elif sz.get("budget_floor_held") and not called:
        # BuyWindowSplit 1a: the remainder floor -- one exhausted line, never two.
        texts.append(hold_reasons.budget_note(hold_reasons.BUDGET_EXHAUSTED, {
            "floor": True, "n": sz.get("budget_floor_shares"),
            "m": sz.get("budget_full_shares"), "is_pick": is_pick}))
    elif sz.get("budget_exhausted"):
        # A Watchlist "Ready to Enter" name is not "one of today's picks".
        texts.append(hold_reasons.budget_note(
            hold_reasons.BUDGET_EXHAUSTED,
            {"called": True} if called else (None if is_pick else {"is_pick": False})))
    if sz.get("budget_unknown"):
        texts.append(hold_reasons.budget_note(
            hold_reasons.BUDGET_UNKNOWN, {"why": sz.get("budget_reason")}))
    return "".join(
        f'<div {_NOTE_STYLE}>📐 {_html.escape(t)}</div>' for t in texts if t)


def _budget_banner(budget: "dict | None", list_label: str = "this list") -> str:
    """Status line at the top of an email's picks section, or "" when the
    caller passed no budget (older callers). One line per state; a budget that
    could not be checked says so rather than going silent. Escaped."""
    if not isinstance(budget, dict):
        return ""
    state = budget.get("state")
    lines = []
    if state == "ok":
        # U7 C3: the Robinhood net-capital check's disclosure rides the status
        # line (escaped with it below; a missing `broker_rec` says nothing).
        lines.append(hold_reasons.budget_status_line(
            budget.get("pct_used"), budget.get("used_logged"),
            budget.get("used_allocated"), budget.get("used_list"),
            budget.get("left"), list_label=list_label)
            + hold_reasons.leverage_status_suffix(
                budget.get("leverage"), budget.get("leverage_max"),
                budget.get("leverage_left"))
            + broker_frame.disclosure_text(
                budget.get("broker_rec"), NET_CAPITAL_BROKER_GAP_NOTE_PCT))
        if budget.get("over_line_pct") is not None:
            lines.append(hold_reasons.budget_over_line(budget.get("over_line_pct")))
        # LeverageLimits C4: why today's limit is the drawdown tier's (None = the normal limit).
        lines.append(leverage_limits.tier_clause(budget))
        # LeverageLimits C5-2b: what a frozen broker cash copy did to these sizes (None = nothing).
        lines.append(cash_as_of.floor_clause(budget))
        # BuyWindowSplit 1a-ii: the emailed sizes the used budget includes, only when an emailed card was cut
        # by it (shares + email time, no dollars). Absent keys say nothing.
        lines.append(budget_room.held_by_text(
            budget.get("holders"), budget.get("limited"), "ok"))
    elif state == "called" and budget.get("called_by") == leverage_limits.CALLED_BY:
        # LeverageLimits B: the same banner the app shows (one voice, no $ to mask).
        lines.append(hold_reasons.leverage_banner_text(
            budget.get("leverage"), budget.get("basis_source"), budget.get("leverage_max")))
        lines.append(leverage_limits.tier_clause(budget))      # LeverageLimits C4
        lines.append(cash_as_of.floor_clause(budget))
    elif state == "called":
        lines.append(hold_reasons.budget_note(
            hold_reasons.BUDGET_EXHAUSTED, {"called": True}))
        lines.append(cash_as_of.floor_clause(budget))
    else:
        lines.append(hold_reasons.budget_note(
            hold_reasons.BUDGET_UNKNOWN, {"why": budget.get("reason")}))
    inner = "".join(
        f'<div style="color:#cbd5e1;font-size:12px;margin-top:2px">{_html.escape(t)}</div>'
        for t in lines if t)
    return (
        f'<div style="border-left:4px solid #64748b;background:#14171c;border-radius:0 6px 6px 0;'
        f'padding:8px 16px;margin:0 0 12px 0;font-family:Arial,Helvetica,sans-serif">'
        f'{inner}</div>'
    )


def _budget_save_failed_footer(budget: "dict | None") -> str:
    """Footer disclosure when this run could not record the sizes it just
    emailed -- a later surface would otherwise hand out the same budget again."""
    if not isinstance(budget, dict) or not budget.get("save_failed"):
        return ""
    return (
        '<div style="font-family:Arial,Helvetica,sans-serif;color:#f59e0b;font-size:11px;'
        'margin-top:12px">⚠️ Today&#39;s budget record couldn&#39;t be saved — later '
        'suggestions may not account for these.</div>'
    )


def _wash_note_html(wash_notes: "dict[str, str] | None", ticker) -> str:
    """One amber line under a pick's card when the name was sold at a loss inside the
    wash-sale window (`wash_sale_note.note`, built by the cron lane). `wash_notes` is
    {TICKER: plain-text note}; None / empty / no entry for `ticker` renders "" so every
    caller without a note stays byte-identical. Escaped here, at the HTML sink; the
    email is never masked (the Hide values toggle is an app-session setting)."""
    if not wash_notes:
        return ""
    want = str(ticker or "").strip().upper()
    text = next((v for k, v in wash_notes.items() if str(k).strip().upper() == want), None)
    if not text:
        return ""
    from stock_analyzer.util import safe_html as _sh
    return f'<div style="color:#fbbf24;font-size:12px;margin-top:4px">{_sh(text)}</div>'


def _rr_line_html(item) -> str:
    """Home's Grow Today entry R:R line (grow_rr_note.card_note: the same function and text)
    for an email pick card; "" when the R:R meets the bar (EmailRrBelowBarUnflagged, B4 C1)."""
    note = grow_rr_note.card_note(item.get("entry_rr") if isinstance(item, dict) else None)
    if not isinstance(note, dict) or not isinstance(note.get("text"), str):
        return ""
    return ('<div style="color:#a8a29e;font-size:12px;margin-top:4px">'
            + _html.escape(note["text"]) + "</div>")


def _price_unchecked_line_html(item) -> str:
    """One muted line under a SIZED pick card when its price couldn't be checked against a second
    source (XcheckGrowTodaySize C2): the note's own `why` text (`price_dispute_hold`'s
    "T's price couldn't be checked against a second source"), under the same "Not checked:" label
    the Watchlist card prints for its own unchecked notes. The card stays the app's call (a buy
    with its size); the line only states the missing check. "" when the pick carries no
    `price_unchecked` note (an agreeing name), so every other caller stays byte-identical.
    Escaped here, at the HTML sink."""
    note = item.get("price_unchecked") if isinstance(item, dict) else None
    why = note.get("why") if isinstance(note, dict) else None
    if not isinstance(why, str) or not why.strip():
        return ""
    return ('<div style="color:#78716c;font-size:11px;margin-top:4px">Not checked: '
            + _html.escape(why) + "</div>")


def _sizing_cap_note(sz: dict, budget: "dict | None" = None, is_pick: bool = True) -> str:
    """Budget markers (if any) followed by the concentration-cap disclosure
    row. `budget=None` keeps every pre-budget caller byte-identical."""
    return _budget_notes(sz, budget, is_pick) + _cap_note_core(sz)


def _cap_note_core(sz: dict) -> str:
    """Concentration-cap disclosure row for an email card, or "" when silent.

    Five distinct cases, none of which may pass unexplained (an email that
    silently drops the size line reads as "no opinion" rather than "the cap
    bound"):
      * ceiling_capped     — a size was suggested, but trimmed to the single-
                             name book cap.
      * capital_capped     — (F-255) a size was suggested, but trimmed to the
                             SEPARATE net-capital cap. NOT mutually exclusive
                             with ceiling_capped: risk.position_sizing applies
                             the capital cap AFTER the ceiling cap, so a size
                             already capped by the book ceiling can be capped
                             FURTHER by capital — both notes render together
                             when both are true, so neither fact is dropped.
      * ceiling_infeasible — one share alone breaches the book cap, so no size
                             was suggested at all.
      * capital_infeasible — (F-255) one share alone breaches the SEPARATE
                             net-capital cap (or net_capital <= 0 / margin-
                             called), so no size was suggested at all.
      * stop_infeasible    — price is at/below the name's ATR stop, so there is
                             no room between entry and stop to size against.
    The four "infeasible"/"capped-only" terminal states are mutually exclusive
    per `_position_size_for_render`'s own branching (only one of stop/ceiling/
    capital "no size" reasons is ever set, and a terminal reason never carries
    ceiling_capped/capital_capped) — so checking them in sequence after the
    capped-notes block never double-renders. All interpolated values are
    numbers this module computed, not free text.
    """
    parts = []
    if sz.get("ceiling_capped") and sz.get("uncapped_shares") is not None:
        parts.append(
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 Size capped at {int(SINGLE_NAME_CEILING)}% single-name limit — '
            f'risk-budget size would be {int(sz["uncapped_shares"])} {share_word(int(sz["uncapped_shares"]))}.</div>'
        )
    if sz.get("capital_capped") and sz.get("capital_pct") is not None:
        parts.append(
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 Size also capped at {int(NET_CAPITAL_POSITION_CAP_PCT)}% of net capital (margin-aware) — '
            f'now ~{float(sz["capital_pct"]):.0f}% of your actual capital.</div>'
        )
    _room = _room_note(sz)
    if _room is not None:
        # S-D (2026-10-19): sized, but trimmed by what is already held. One
        # shared helper so the email and the app word it identically.
        parts.append(
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 {_html.escape(_room)}.</div>'
        )
    elif sz.get("room_capped") and "shares" in sz:
        # Fallback when the sizing lacks the fields the helper needs.
        if sz.get("post_capital_pct") is not None and sz.get("room_binding") == "capital":
            parts.append(
                f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
                f'📐 Size capped by what you already hold — now ~{float(sz["post_capital_pct"]):.0f}% '
                f'of your net capital.</div>'
            )
        elif sz.get("post_portfolio_pct") is not None:
            parts.append(
                f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
                f'📐 Size capped by what you already hold — now ~{float(sz["post_portfolio_pct"]):.0f}% '
                f'of the book.</div>'
            )
    if parts:
        return "".join(parts)
    if sz.get("room_infeasible"):
        _on_cap = sz.get("room_binding") == "capital"
        _now = sz.get("existing_capital_pct") if _on_cap else sz.get("existing_gross_pct")
        _cap = NET_CAPITAL_POSITION_CAP_PCT if _on_cap else SINGLE_NAME_CEILING
        _basis = "of your net capital" if _on_cap else "of the book"
        _now_txt = f" ({float(_now):.0f}% {_basis} now)" if _now is not None else ""
        return (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 No add size suggested — what you already hold{_now_txt} leaves no room '
            f'under the {int(_cap)}% cap.</div>'
        )
    if sz.get("holding_unknown"):
        return (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 No add size suggested — your current holding couldn&#39;t be read.</div>'
        )
    if sz.get("ceiling_infeasible") and sz.get("one_share_pct") is not None:
        return (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 No size suggested — one share is ~{float(sz["one_share_pct"]):.0f}% of the book, '
            f'above the {int(SINGLE_NAME_CEILING)}% single-name ceiling.</div>'
        )
    if sz.get("capital_infeasible") and sz.get("one_share_capital_pct") is not None:
        return (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 No size suggested — one share is ~{float(sz["one_share_capital_pct"]):.0f}% of your net capital, '
            f'above the {int(NET_CAPITAL_POSITION_CAP_PCT)}% net-capital cap (margin-aware).</div>'
        )
    # net_capital <= 0 (margin-called): _position_size_for_render leaves
    # one_share_capital_pct None, so the arm above can't fire — without this
    # the card would show a silently empty sizing slot on the worst possible day.
    if sz.get("capital_infeasible"):
        return (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 No size suggested — your net capital after the margin debit is at '
            f'or below zero.</div>'
        )
    if sz.get("stop_infeasible") and sz.get("stop_at") is not None:
        return (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 No size suggested — price is at or below this name&#39;s '
            f'${float(sz["stop_at"]):,.2f} ATR stop.</div>'
        )
    return ""


def _book_drift_banner(verdict: dict | None) -> str:
    """Book-vs-broker drift disclosure for an email, or "" when silent.

    F-252 follow-up (2026-08-24): the suggested share sizes in this email are
    computed from the app's own `portfolio_value` — a book-wide sum — which
    can silently disagree with what the broker actually shows. Since
    `portfolio_value` is a single denominator shared by every pick, a drift
    on ANY held ticker corrupts the sizing for every new pick in this email,
    including names that have nothing to do with the drifted ticker — so this
    renders ONE book-wide banner, not a per-pick note.

    Renders ONLY on `verdict["state"] == "drift"` — a real, actionable
    mismatch. Silent on "unknown"/"stale_clean"/"awaiting_sync"/"none" and on
    `None` (SnapTrade not configured, no capture yet, or the drift check
    itself failed). This deliberately diverges from the in-app Home banner,
    which also renders on "unknown" (a QUERIED surface, where silence + a
    green tick would fail open into looking clean). This is a PUSH surface:
    it never implies broker verification happened, so silence here does not
    assert cleanliness — rendering "unknown" on every push email a user with
    no broker linked ever receives is exactly the amber-fatigue this
    module's own docstring principle warns against. Fire only on a positive,
    actionable finding.

    Never changes a suggested share count — annotation only.
    """
    if not isinstance(verdict, dict) or verdict.get("state") != "drift":
        return ""
    impact = verdict.get("impact")
    if not isinstance(impact, dict):
        impact = {}
    overstated = impact.get("overstated") or 0.0
    _amt = f" (~${abs(float(overstated)):,.0f} of book value in question)" if overstated else ""
    return (
        f'<div style="border-left:4px solid #f59e0b;background:#1c1710;border-radius:0 6px 6px 0;'
        f'padding:10px 16px;margin:0 0 12px 0;font-family:Arial,Helvetica,sans-serif">'
        f'<div style="color:#f59e0b;font-weight:700;font-size:12px">'
        f'⚠️ Your recorded book disagrees with your broker{_amt}</div>'
        f'<div style="color:#cbd5e1;font-size:12px;margin-top:3px">'
        f'The suggested share sizes below are computed from the app\'s portfolio value — '
        f'verify the size against your actual account before acting.</div>'
        f'</div>'
    )


def _macro_coverage_banner(expired: "list[dict] | None") -> str:
    """Macro calendar coverage disclosure for an email, or "" when silent.

    Modelled on `_book_drift_banner`: same silent-unless-positive shape, same
    HTML conventions.

    Returns "" for None (could not verify), "" for [] (nothing expired), and
    "" when nothing in the list is overdue.  Fires only when at least one
    recurring series is genuinely overdue — i.e. today is past the date the
    next release was expected based on the series' own cadence.

    Never changes a suggested share count — annotation only.
    """
    if not isinstance(expired, list) or not expired:
        return ""
    overdue = [e for e in expired if e.get("is_overdue")]
    if not overdue:
        return ""
    names = ", ".join(e.get("name", "") for e in overdue)
    return (
        f'<div style="border-left:4px solid #ef4444;background:#1c0a0a;border-radius:0 6px 6px 0;'
        f'padding:10px 16px;margin:0 0 12px 0;font-family:Arial,Helvetica,sans-serif">'
        f'<div style="color:#ef4444;font-weight:700;font-size:12px">'
        f'&#9888;&#65039; Macro calendar blind spot — {names} is overdue and not on the calendar</div>'
        f'<div style="color:#cbd5e1;font-size:12px;margin-top:3px">'
        f'Picks above cleared every other gate but were NOT screened against this release. '
        f'This is not “no macro events are near.” Update the calendar in the app '
        f'(\U0001f9fa System Trust → Reference data).</div>'
        f'</div>'
    )


def _exit_check_unavailable_banner() -> str:
    """"Could not check for exits" disclosure for the morning-action email.

    2026-09-24 app review, Top-5 #1 / A1. Deliberately NOT modelled on
    `_book_drift_banner`'s silence-on-None: that None is mostly benign (no
    broker linked, no capture yet), so firing on every such email would be
    the amber-fatigue its own docstring warns against. This banner's trigger
    is different in kind — `exit_signals` is written every premarket run for
    every held ticker, so a failed read here is never "not configured," it
    is always a genuine check failure. Absent this banner, an empty
    exit_alerts list is indistinguishable from "checked, nothing to exit" —
    on the one email that also tells the user to deploy new capital. Always
    renders when called; the caller (`render_daily_action_email`) is
    responsible for calling it only when the read actually failed.
    """
    return (
        f'<div style="border-left:4px solid #f59e0b;background:#1c1710;border-radius:0 6px 6px 0;'
        f'padding:12px 16px;margin:0 0 16px 0;font-family:Arial,Helvetica,sans-serif">'
        f'<div style="color:#f59e0b;font-weight:700;font-size:12px;letter-spacing:.3px">'
        f'⚠️ COULD NOT CHECK FOR EXITS TODAY</div>'
        f'<div style="color:#cbd5e1;font-size:12px;margin-top:4px">'
        f'The exit-signal read failed, so this is NOT a clean check — it does '
        f'not mean you have nothing to exit. Open \U0001f3e0 Home to confirm '
        f'before acting on the pick below.</div>'
        f'</div>'
    )


# Per-kind accent + headline label for the email cards.
_KIND_STYLE = {
    "stop_breach":        ("#ef4444", "🛑 STOP BREACH"),
    "deterioration_exit": ("#f97316", "📉 DETERIORATION EXIT"),
    "sell_signal_exit":   ("#f97316", "📉 SELL BEFORE EARNINGS"),   # SellSignalEitherOr: a Strong Sell exits before its report
    "risk_off_derisk":    ("#f59e0b", "🛡️ RISK-OFF TRIM"),
}


def _pr_key(a) -> str:
    from stock_analyzer.protective_resend import alert_key
    return alert_key(a)


def _pr_card_headline(a, default) -> str:
    from stock_analyzer.protective_resend import card_headline
    return card_headline(a, default)


def _pr_watch_box_label() -> str:
    from stock_analyzer.protective_resend import WATCH_BOX_LABEL
    return WATCH_BOX_LABEL


def _fmt_first_emailed(iso) -> str:
    """"Mon Nov 23" from an ISO date, "" when it can't be read."""
    try:
        from datetime import date as _date
        d = _date.fromisoformat(str(iso)[:10])
        return f"{d:%a %b} {d.day}"
    except Exception:
        return ""


def _dark_shell(inner_html: str) -> str:
    """Wrap a dark-themed email's content in a full-width table cell carrying the
    page background. Yahoo / Gmail strip or override <body> styling (the
    db-outage email's docstring explains), leaving near-white text on white;
    `bgcolor` on a table cell survives where <body> styles don't."""
    return (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;background:#0c0a09">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'bgcolor="#0c0a09" style="background:#0c0a09"><tr><td style="padding:20px">'
        '<div style="max-width:640px;margin:0 auto">'
        + inner_html +
        '</div></td></tr></table></body></html>'
    )


def render_alert_email(
    alerts: list[dict],
    built_at: str,
    velocity_alerts: list[dict] | None = None,
    split_withheld: list[str] | None = None,
    footer_lines: list[str] | None = None,
    day_n: "dict | None" = None,
    first_emailed: "dict | None" = None,
    resend_reason: "str | None" = None,
    footer_tickers: "list[str] | None" = None,
    broker_only: "list[dict] | None" = None,
) -> tuple[str, str]:
    """Return (subject, html_body) for the protective-alert email.

    Protective-email Batch 1 (all four optional; omitted = byte-identical output):
    `day_n` {kind:TICKER -> trading-day number | None} and `first_emailed`
    {kind:TICKER -> "YYYY-MM-DD"} add a "Still open: day N (first emailed Mon Nov 23)"
    line to each alert open since an earlier day; `resend_reason` (the
    `protective_resend.decide` reason) sets the subject of a re-send ("still_open":
    "still open, day N"; "worse": "protective action larger today") and swaps the
    standing footer's "only when the set changes" for the re-send rule;
    `footer_tickers` names a footer-only run's subject ("stop notes").

    Sell-cards Batch 3 (omitted = byte-identical output): an alert's optional
    `broker_line` (`broker_qty_check.card_line`, escaped here) prints under its card, and
    `broker_only` ([{"ticker", "line"}], `compute_protective_alerts`'s Robinhood-only
    positions) prints a neutral "not protected" section styled like `split_withheld`; a
    run with nothing else to say still sends (the caller's responsibility), with its own
    subject. A "Still open: day N" line rides on each such section from `day_n`
    (key `broker_only:TICKER`).

    `footer_lines` (optional, finding #26 C3): plain lines printed above the
    standing footer, e.g. the one-time "stops recalculated" note and any holding
    whose stop is on a limited basis. Escaped here.

    `alerts` are the hard protective signals (stop breaches, EXIT, risk-off).
    `velocity_alerts` (optional) are WATCH tickers whose composite score is
    accelerating downward — shown as a separate section below hard alerts.
    `split_withheld` (optional, finding D1) — tickers whose deterioration
    signals were withheld this run because an unaccounted split makes their
    cost basis unreliable; shown as its own informational section, never
    styled as alarming (a withheld signal is a data-integrity disclosure,
    not a protective action).
    At least one of alerts / velocity_alerts / split_withheld must be
    non-empty (caller's responsibility) — a split-withheld-only run must
    still send an email, or the disclosure this parameter exists for would
    itself go silently unreported.
    """
    velocity_alerts = velocity_alerts or []
    split_withheld = split_withheld or []
    broker_only = [b for b in (broker_only or []) if isinstance(b, dict) and b.get("ticker")]
    footer_html = "".join(
        f'<div style="margin-bottom:4px">{_html.escape(str(l))}</div>'
        for l in (footer_lines or []))
    n = len(alerts)
    n_vel = len(velocity_alerts)
    n_split = len(split_withheld)
    tickers = ", ".join(dict.fromkeys(str(a.get("ticker") or "") for a in alerts if a.get("ticker")))
    vel_tickers = ", ".join(dict.fromkeys(str(v.get("ticker") or "") for v in velocity_alerts if v.get("ticker")))
    split_tickers = ", ".join(dict.fromkeys(split_withheld))
    broker_tickers = ", ".join(dict.fromkeys(str(b.get("ticker")) for b in broker_only))

    # Priority: a real protective action always leads; then an early warning;
    # then — only when NEITHER exists — the split disclosure itself becomes
    # the subject, so a split-withheld-only run is never mistaken for "0
    # WATCH signals accelerating" (the bug this three-way branch avoids).
    _day_ns = [v for v in ((day_n or {}).get(_pr_key(a)) for a in alerts)
               if isinstance(v, int) and not isinstance(v, bool)]
    if alerts and resend_reason == "still_open" and _day_ns:
        subject = f"DRISHTA · still open, day {max(_day_ns)} — {tickers}"
    elif alerts and resend_reason == "worse":
        subject = f"DRISHTA · protective action larger today — {tickers}"
    elif alerts:
        subject = f"DRISHTA · {n} protective action{'s' if n != 1 else ''} today — {tickers}"
    elif velocity_alerts:
        subject = (f"DRISHTA · {n_vel} WATCH accelerating — {vel_tickers}"
                   if n_vel == 1 else
                   f"DRISHTA · {n_vel} WATCH signals accelerating — {vel_tickers}")
    elif broker_only:
        subject = f"DRISHTA · Robinhood position not protected — {broker_tickers}"
    elif footer_tickers and not split_withheld:
        subject = f"DRISHTA · stop notes — {', '.join(dict.fromkeys(str(t) for t in footer_tickers))}"
    else:
        subject = f"DRISHTA · signal{'s' if n_split != 1 else ''} withheld — {split_tickers}"

    cards = []
    for a in alerts:
        accent, label = _KIND_STYLE.get(a.get("kind", ""), ("#f59e0b", "ACTION"))
        label = _pr_card_headline(a, label)     # B1: a watch-the-close stop is not "STOP BREACH"
        ticker = _html.escape(str(a.get("ticker") or ""))
        directive = _html.escape(str(a.get("directive") or ""))
        why = _html.escape(str(a.get("why") or ""))
        trigger = _html.escape(str(a.get("trigger") or ""))
        wt = a.get("weight")
        pnl = a.get("pnl_pct")
        meta = []
        if wt is not None:
            meta.append(f"{float(wt):.1f}% of book")
        if pnl is not None:
            meta.append(f"P&amp;L {float(pnl):+.1f}%")
        meta_str = "  ·  ".join(meta)
        _dn = (day_n or {}).get(_pr_key(a))
        # Robinhood's count beside this card (never a size; plain text, escaped).
        _bl = a.get("broker_line")
        broker_line_html = (
            f'<div style="color:#a8a29e;font-size:12px;margin-top:4px">{_html.escape(str(_bl))}</div>'
            if _bl else "")
        still_open_html = ""
        if isinstance(_dn, int) and not isinstance(_dn, bool) and _dn >= 2:
            _since = _fmt_first_emailed((first_emailed or {}).get(_pr_key(a)))
            still_open_html = (
                f'<div style="color:#fbbf24;font-size:12px;margin-top:4px"><b>Still open:</b> '
                f'day {_dn}' + (f' (first emailed {_html.escape(_since)})' if _since else '') + '</div>')
        cards.append(f"""
        <div style="border-left:4px solid {accent};background:#1c1917;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:0 0 10px 0;font-family:Arial,Helvetica,sans-serif">
          <div style="color:{accent};font-weight:700;font-size:13px;letter-spacing:.3px">
            {label} &nbsp;·&nbsp; <span style="color:#e5e7eb">{ticker}</span>
            {f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;{meta_str}</span>' if meta_str else ''}
          </div>
          <div style="color:#f1f5f9;font-size:14px;margin-top:6px"><b style="color:{accent}">→ ACT:</b> {directive}</div>
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:4px"><b>Why:</b> {why}</div>' if why else ''}
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:2px"><b>Trigger:</b> {trigger}</div>' if trigger else ''}{broker_line_html}{still_open_html}
        </div>""")

    # Velocity section — WATCH positions whose composite score is trending down
    vel_html = ""
    if velocity_alerts:
        vel_rows = []
        for v in velocity_alerts:
            t   = _html.escape(str(v.get("ticker") or ""))
            d   = v.get("delta")
            nd  = v.get("n_days")
            ns  = v.get("newest_score")
            os_ = v.get("oldest_score")
            d_str  = f"{float(d):+.1f} pts" if d is not None else ""
            nd_str = f"over {nd} days" if nd is not None else ""
            sc_str = (f"{float(os_):.0f} → {float(ns):.0f}"
                      if os_ is not None and ns is not None else "")
            detail = "  ·  ".join(x for x in [sc_str, d_str, nd_str] if x)
            vel_rows.append(f"""
            <div style="border-left:3px solid #f59e0b;background:#1c1400;border-radius:0 6px 6px 0;
                        padding:10px 14px;margin:0 0 8px 0;font-family:Arial,Helvetica,sans-serif">
              <div style="color:#f59e0b;font-weight:700;font-size:12px;letter-spacing:.3px">
                ⚡ WATCH ACCELERATING &nbsp;·&nbsp; <span style="color:#e5e7eb">{t}</span>
              </div>
              {f'<div style="color:#cbd5e1;font-size:12px;margin-top:4px">Score {_html.escape(detail)}</div>' if detail else ''}
              <div style="color:#a8a29e;font-size:12px;margin-top:3px">
                Not yet at TRIM — but deteriorating faster than usual. Open the app to review.
              </div>
            </div>""")
        vel_html = f"""
        <div style="margin-top:{14 if alerts else 0}px">
          {f'<div style="font-family:Arial,Helvetica,sans-serif;color:#9ca3af;font-size:11px;font-weight:600;letter-spacing:.3px;margin-bottom:8px">EARLY WARNING</div>' if alerts else ''}
          {''.join(vel_rows)}
        </div>"""

    # Split-withheld section (D1) — deliberately NEUTRAL styling (gray, not
    # orange/red): this is a data-integrity disclosure, not a protective
    # action or an early warning. Rare and self-healing (resolves the
    # moment the split is corrected on Home), so it must not read as urgent.
    split_html = ""
    if split_withheld:
        split_html = f"""
        <div style="margin-top:{14 if (alerts or velocity_alerts) else 0}px;
                    border-left:3px solid #6b7280;background:#18181b;border-radius:0 6px 6px 0;
                    padding:10px 14px;font-family:Arial,Helvetica,sans-serif">
          <div style="color:#9ca3af;font-weight:700;font-size:12px;letter-spacing:.3px">
            ℹ️ SIGNAL WITHHELD &nbsp;·&nbsp; <span style="color:#e5e7eb">{_html.escape(split_tickers)}</span>
          </div>
          <div style="color:#a8a29e;font-size:12px;margin-top:4px">
            An unaccounted stock split makes {'its' if n_split == 1 else 'their'} cost basis
            unreliable, so deterioration signals were withheld this run. Apply the split
            adjustment on 🏠 Home to restore normal signals.
          </div>
        </div>"""

    # Robinhood-only section (sell-cards Batch 3) — NEUTRAL like the split disclosure: a
    # journal gap the owner fixes by logging the buy, not an engine fault. One row per
    # position with the day it has been open.
    broker_html = ""
    if broker_only:
        _bo_rows = []
        for b in broker_only:
            _bn = (day_n or {}).get(_pr_key({"kind": "broker_only", "ticker": b.get("ticker")}))
            _bo_since = _fmt_first_emailed(
                (first_emailed or {}).get(_pr_key({"kind": "broker_only", "ticker": b.get("ticker")})))
            _bo_open = ""
            if isinstance(_bn, int) and not isinstance(_bn, bool) and _bn >= 2:
                _bo_open = (f'<div style="color:#fbbf24;font-size:12px;margin-top:3px"><b>Still open:</b> '
                            f'day {_bn}' + (f' (first emailed {_html.escape(_bo_since)})' if _bo_since else '')
                            + '</div>')
            _bo_rows.append(
                f'<div style="color:#a8a29e;font-size:12px;margin-top:4px">'
                f'<b style="color:#e5e7eb">{_html.escape(str(b.get("ticker")))}</b> · '
                f'{_html.escape(str(b.get("line") or ""))}</div>{_bo_open}')
        broker_html = f"""
        <div style="margin-top:{14 if (alerts or velocity_alerts or split_withheld) else 0}px;
                    border-left:3px solid #6b7280;background:#18181b;border-radius:0 6px 6px 0;
                    padding:10px 14px;font-family:Arial,Helvetica,sans-serif">
          <div style="color:#9ca3af;font-weight:700;font-size:12px;letter-spacing:.3px">
            ⚠️ NOT PROTECTED &nbsp;·&nbsp; <span style="color:#e5e7eb">{_html.escape(broker_tickers)}</span>
          </div>
          {''.join(_bo_rows)}
        </div>"""

    if alerts:
        subtitle = (f"{n} protective action{'s' if n != 1 else ''}"
                    + (f" · {n_vel} WATCH accelerating" if n_vel else "")
                    + (f" · {n_split} signal{'s' if n_split != 1 else ''} withheld" if n_split else "")
                    + f" · built {_html.escape(_fmt_built_at(built_at))} ET")
    elif velocity_alerts:
        subtitle = (f"{n_vel} early warning{'s' if n_vel != 1 else ''}"
                    + (f" · {n_split} signal{'s' if n_split != 1 else ''} withheld" if n_split else "")
                    + f" · built {_html.escape(_fmt_built_at(built_at))} ET")
    elif broker_only:
        subtitle = (f"{len(broker_only)} Robinhood position{'s' if len(broker_only) != 1 else ''} not protected"
                    + f" · built {_html.escape(_fmt_built_at(built_at))} ET")
    elif footer_tickers and not split_withheld:
        subtitle = f"stop notes · built {_html.escape(_fmt_built_at(built_at))} ET"
    else:
        subtitle = (f"{n_split} signal{'s' if n_split != 1 else ''} withheld"
                    + f" · built {_html.escape(_fmt_built_at(built_at))} ET")

    # The standing footer's last sentence is true only for the old once-per-set rule;
    # with a re-send reason (the cron always passes one) it states the daily re-send.
    _send_rule = ("You receive this when the set changes, and again every trading day "
                  "while a protective call stays open (or when it gets larger)."
                  if resend_reason is not None else
                  "You receive this only when the set changes.")

    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto">
        <div style="font-family:Arial,Helvetica,sans-serif;color:#f9fafb;font-size:18px;font-weight:700;margin-bottom:4px">
          DRISHTA · Protective Alerts
        </div>
        <div style="font-family:Arial,Helvetica,sans-serif;color:#9ca3af;font-size:12px;margin-bottom:16px">
          {subtitle}
        </div>
        {''.join(cards)}
        {vel_html}
        {split_html}{broker_html}
        <div style="font-family:Arial,Helvetica,sans-serif;color:#6b7280;font-size:11px;margin-top:18px;
                    border-top:1px solid #292524;padding-top:10px">
          {footer_html}
          Protective signals (stop breaches · deterioration EXIT · risk-off trim) are directives —
          not auto-executed, open DRISHTA to act. Early-warning WATCH velocity is informational only
          (the position has not yet reached TRIM). Signal-withheld notices mean a suspected
          unaccounted stock split, not a protective action. {_send_rule}
        </div>
      </div>
    """)
    return subject, body


def render_test_email(n_alerts: int, built_at: str) -> tuple[str, str]:
    """A delivery-test email (subject, html) — proves the Resend → inbox path
    without waiting for a real protective trigger. Includes today's computed count
    so it also confirms the engine ran."""
    subject = "DRISHTA · alerts pipeline test — delivery OK"
    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto;font-family:Arial,Helvetica,sans-serif">
        <div style="color:#f9fafb;font-size:18px;font-weight:700">DRISHTA · Pipeline Test</div>
        <div style="color:#22c55e;font-size:14px;margin-top:10px">
          ✅ If you're reading this, the protective-alert email path works
          (Resend → your inbox).
        </div>
        <div style="color:#a8a29e;font-size:13px;margin-top:10px">
          The engine ran and found <b style="color:#e5e7eb">{n_alerts}</b> protective
          action{'s' if n_alerts != 1 else ''} today. Real alerts (stop breaches ·
          deterioration EXIT · risk-off trim) arrive here automatically, once per ET
          trading day, only when the set changes.
        </div>
        <div style="color:#6b7280;font-size:11px;margin-top:16px;border-top:1px solid #292524;padding-top:10px">
          Sent by a manual test run · built {_html.escape(_fmt_built_at(built_at))} ET. No action needed.
        </div>
      </div>
    """)
    return subject, body


def render_db_outage_email(lane: str, lane_label: str, what_did_not_run: str,
                           detail: str, built_at: str) -> tuple[str, str]:
    """Email (subject, html) for "this lane could not read the database".

    Deliberately NOT reused from `_notify_failure`'s renderer: that email means
    "the code crashed, go read a traceback." This one means something different
    and more useful — "the lane ran correctly and could not see your book."

    Tone is load-bearing. The tempting version says "⚠️ your positions may be
    unprotected!" — that manufactures alarm out of an ABSENCE of data, which is
    exactly what the calm-advisor persona forbids. State precisely what did not
    happen, state that we have no market opinion right now because we could not
    see anything, and stop.

    STYLING DIFFERS FROM EVERY OTHER RENDERER IN THIS MODULE, ON PURPOSE.
    The others put `background:#0c0a09` on <body> and then use near-white text.
    Yahoo, Gmail and most webmail STRIP or override <body> styling, so the dark
    background disappears and the light text is left on white — verified live on
    2026-08-16, where the title and the entire "What to check" list rendered
    nearly invisible. That is tolerable on an informational email and NOT
    tolerable here: this one is read at 8am when something is actually wrong,
    and the actionable list was the least legible part of it. So this renderer
    uses dark-on-light with the background on a wrapping <div> the clients
    respect. Don't "make it consistent" with the others without re-testing in a
    real inbox.

    Pure string building: no DB, no Streamlit, no
    imports beyond this module's existing three — the whole point is that this
    path still works when Supabase does not.
    """
    subject = f"🔴 DRISHTA: {lane_label} did NOT run — database unreachable"
    body = f"""<!DOCTYPE html><html><body style="margin:0;padding:20px;background:#f4f4f5">
      <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #d4d4d8;
                  border-radius:8px;padding:22px;font-family:Arial,Helvetica,sans-serif">
        <div style="color:#18181b;font-size:18px;font-weight:700">
          DRISHTA · scheduled run did not complete
        </div>

        <div style="color:#b91c1c;font-size:15px;margin-top:14px;font-weight:700">
          {_html.escape(what_did_not_run)}
        </div>

        <div style="color:#3f3f46;font-size:13px;margin-top:12px">
          DRISHTA could not read your holdings from Supabase, so the
          <b style="color:#18181b">{_html.escape(lane_label)}</b> lane had nothing to work from.
        </div>
        <div style="color:#3f3f46;font-size:12px;margin-top:8px;font-family:monospace;
                    background:#f4f4f5;border:1px solid #e4e4e7;padding:8px 10px;border-radius:4px">
          {_html.escape(str(detail))[:400]}
        </div>

        <div style="color:#3f3f46;font-size:13px;margin-top:14px;
                    border-left:3px solid #a1a1aa;padding-left:10px">
          <b style="color:#18181b">This is an infrastructure fault, not a market signal.</b>
          DRISHTA has no opinion on your positions right now, because it could not see them.
          Nothing here says anything about what the market did.
        </div>

        <div style="color:#3f3f46;font-size:13px;margin-top:14px">
          <b style="color:#18181b">What to check</b>
          <ol style="margin:6px 0 0 18px;padding:0;color:#3f3f46">
            <li>Supabase project status — is the instance paused or down?</li>
            <li>Is <span style="font-family:monospace;color:#18181b">SUPABASE_KEY</span> still the
                <b>service-role / secret</b> key (not the publishable/anon one)?</li>
            <li>Railway → Shared Variables — are the Supabase vars attached to this cron service?</li>
            <li>Open DRISHTA. If the app also shows an empty portfolio, the outage is real.</li>
          </ol>
        </div>

        <div style="color:#52525b;font-size:11px;margin-top:16px;border-top:1px solid #e4e4e7;padding-top:10px">
          Lane <span style="font-family:monospace">{_html.escape(lane)}</span> ·
          attempted {_html.escape(_fmt_built_at(built_at))} ET.
          You are receiving this because a scheduled run could not reach the database —
          silence would have been indistinguishable from "nothing to report".
        </div>
      </div>
    </body></html>"""
    return subject, body


def render_pullback_email(pb: dict, built_at: str,
                          book_state: "dict | None" = None) -> tuple[str, str]:
    """Reactive pullback-awareness email (subject, html) — the market actually fell
    today. AWARENESS, not an action: it reports exposure (reality observed), while
    the actionable de-risk, if warranted, comes in the pre-market protective email.
    Caller guarantees `pb` is a real pullback (index_pct ≤ threshold).

    `book_state` (R7 C2, `pullback_book.state`): when its `caveat` is True the "~N%"
    line is KEPT and a one-line note under it says what it was measured on. None, or
    caveat False, renders exactly as before."""
    idx = pb.get("index_pct", 0.0)
    book = pb.get("book_implied_pct")
    mult = pb.get("mult")
    sev = pb.get("severity")
    exposed = [str(x) for x in (pb.get("exposed") or [])]
    subject = f"DRISHTA · market pullback today — S&P {idx:+.1f}%"

    book_line = ""
    if book is not None and mult:
        book_line = (f"Your book carries ~<b style=\"color:#e5e7eb\">{mult:.1f}× market</b> "
                     f"exposure → roughly <b style=\"color:#f87171\">{book:+.1f}%</b> today"
                     + (f" ({_html.escape(str(sev))})." if sev else "."))
    exposed_line = ("Most exposed: " + _html.escape(", ".join(exposed))) if exposed else ""
    book_caveat = ""
    if book_line and isinstance(book_state, dict) and book_state.get("caveat"):
        _raw_names = book_state.get("names")
        _names = [str(n) for n in _raw_names] if isinstance(_raw_names, (list, tuple)) else []
        _nm, _nh = book_state.get("n_measured"), book_state.get("n_held")
        _raw_saved = book_state.get("saved")
        _saved = [str(n) for n in _raw_saved] if isinstance(_raw_saved, (list, tuple)) else []
        _unv = bool(book_state.get("unverified"))
        _parts = []
        if _names and not _unv and _nm is not None and _nh is not None:
            _parts.append(f"Measured on {int(_nm)} of {int(_nh)} holdings; "
                          f"{_html.escape(', '.join(_names))} had no live closing price.")
        if _unv or _saved or not _parts:
            _parts.append("Tonight's prices couldn't be confirmed for every holding, "
                          "so treat this figure as approximate.")
        book_caveat = "".join(
            f'<div style="color:#a8a29e;font-size:12px;margin-top:6px">{t}</div>'
            for t in _parts)

    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto;font-family:Arial,Helvetica,sans-serif">
        <div style="color:#f9fafb;font-size:18px;font-weight:700">DRISHTA · Pullback Today</div>
        <div style="border-left:4px solid #f87171;background:#1c1917;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:14px 0">
          <div style="color:#f87171;font-weight:700;font-size:14px">
            📉 S&amp;P 500 closed <b>{idx:+.1f}%</b> today.
          </div>
          {f'<div style="color:#f1f5f9;font-size:14px;margin-top:8px">{book_line}</div>' if book_line else ''}{book_caveat}
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:6px">{exposed_line}</div>' if exposed_line else ''}
        </div>
        <div style="color:#a8a29e;font-size:13px">
          This is awareness, not a directive — pullback timing isn't predictable, exposure is.
          Nobody can call the bottom; check your protective email (pre-market) for any
          stop / EXIT / risk-off actions if conditions warrant. Reacting to a single red day
          is usually how medium-term investors hurt themselves.
        </div>
        <div style="color:#6b7280;font-size:11px;margin-top:16px;border-top:1px solid #292524;padding-top:10px">
          Sent once per qualifying down-day · built {_html.escape(_fmt_built_at(built_at))} ET.
        </div>
      </div>
    """)
    return subject, body


def render_buy_picks_email(picks: list[dict], built_at: str) -> tuple[str, str]:
    """Return (subject, html_body) for the morning high-conviction buy-list email.

    `picks` are `new_pick` dicts from build_daily_briefing's Grow Today — the
    gated "New Positions to Initiate" (caller filters to the Go / composite-
    confirms set and guarantees non-empty). Built to be ACTED ON from a phone:
    ticker · momentum + composite · entry zone · suggested shares/$ · stop, with
    an entry-zone guard since the user may act later than the scan."""
    n = len(picks)
    tickers = ", ".join(dict.fromkeys(str(p.get("ticker") or "") for p in picks if p.get("ticker")))
    subject = f"DRISHTA · {n} buy setup{'s' if n != 1 else ''} today — {tickers}"

    cards = []
    for p in picks:
        ticker = _html.escape(str(p.get("ticker") or ""))
        sector = _html.escape(str(p.get("sector") or ""))
        score  = p.get("score")
        comp   = p.get("composite_score")
        comp_label = _html.escape(str(p.get("composite_label") or ""))
        conv   = _html.escape(str(p.get("conviction") or ""))
        day    = p.get("day_change")
        thesis = _html.escape(str(p.get("thesis") or ""))[:240]
        sz     = p.get("sizing") or {}
        _lo, _hi = sz.get("entry_lo"), sz.get("entry_hi")
        _sh, _tc = sz.get("shares"), sz.get("total_cost")
        _stop, _pp = sz.get("stop"), sz.get("port_pct")
        _cap_note  = _sizing_cap_note(sz)

        score_bits = []
        if score is not None: score_bits.append(f"Momentum {float(score):.0f}")
        # ScoreRound (1c C4): this renderer has no production caller (tests only), so its
        # `:.0f` composite print is named here and left; the live emails use composite_score_text.
        if comp  is not None: score_bits.append(f"Composite {float(comp):.0f}" + (f" ({comp_label})" if comp_label else ""))
        if day   is not None and float(day) >= 4: score_bits.append(f"<b style='color:#22c55e'>+{float(day):.1f}% today</b>")
        score_str = "  ·  ".join(score_bits)

        # The actionable line — only render numbers we actually have.
        act_bits = []
        if _lo is not None and _hi is not None:
            _buy = f"Buy in <b style='color:#e5e7eb'>${float(_lo):.2f}–${float(_hi):.2f}</b>"
            if _sh: _buy += f", ~<b style='color:#e5e7eb'>{int(_sh)} {share_word(int(_sh))}</b>"
            if _tc: _buy += f" (~${float(_tc):,.0f}" + (f", {float(_pp):.1f}% of book" if _pp is not None else "") + ")"
            act_bits.append(_buy)
        if _stop is not None:
            act_bits.append(f"stop <b style='color:#e5e7eb'>${float(_stop):.2f}</b>")
        act_str = "  ·  ".join(act_bits)
        guard = (f"Only act if price is still inside ${float(_lo):.2f}–${float(_hi):.2f}."
                 if _lo is not None and _hi is not None else "")

        cards.append(f"""
        <div style="border-left:4px solid #22c55e;background:#1c1917;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:0 0 10px 0;font-family:Arial,Helvetica,sans-serif">
          <div style="color:#22c55e;font-weight:700;font-size:13px;letter-spacing:.3px">
            🟢 GO — COMPOSITE CONFIRMS &nbsp;·&nbsp; <span style="color:#e5e7eb">{ticker}</span>
            {f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;{sector}</span>' if sector else ''}
            {f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;{conv} conviction</span>' if conv else ''}
          </div>
          {f'<div style="color:#cbd5e1;font-size:12px;margin-top:5px">{score_str}</div>' if score_str else ''}
          {f'<div style="color:#f1f5f9;font-size:14px;margin-top:6px"><b style="color:#22c55e">→ BUY:</b> {act_str}</div>' if act_str else ''}
          {f'<div style="color:#fbbf24;font-size:12px;margin-top:3px">⚠️ {guard}</div>' if guard else ''}
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:4px">{thesis}</div>' if thesis else ''}
          {_cap_note}
        </div>""")

    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto">
        <div style="font-family:Arial,Helvetica,sans-serif;color:#f9fafb;font-size:18px;font-weight:700;margin-bottom:4px">
          DRISHTA · New Positions to Initiate
        </div>
        <div style="font-family:Arial,Helvetica,sans-serif;color:#9ca3af;font-size:12px;margin-bottom:16px">
          {n} high-conviction setup{'s' if n != 1 else ''} · scores as of the {_html.escape(_fmt_built_at(built_at))} ET morning scan
        </div>
        {''.join(cards)}
        <div style="font-family:Arial,Helvetica,sans-serif;color:#6b7280;font-size:11px;margin-top:18px;
                    border-top:1px solid #292524;padding-top:10px">
          High-conviction new-position setups that cleared the gates as of the morning scan — momentum + full
          composite agree, conflicts and over-cap sectors excluded. <b>Verify price is still in the entry zone
          before acting</b> (intraday moves can leave it). Advisory — you decide and place the trade; nothing is
          auto-traded. Check the Economic Calendar for any imminent macro event. You receive this only when the
          set of setups changes; silence means nothing cleared the bar.
        </div>
      </div>
    """)
    return subject, body


def _amber_box(title: str, body: str) -> str:
    """The email's one amber notice box (title and body already escaped / trusted)."""
    return (
        '<div style="border-left:4px solid #f59e0b;background:#1c1710;border-radius:0 6px 6px 0;'
        'padding:10px 16px;margin:0 0 12px 0;font-family:Arial,Helvetica,sans-serif">'
        '<div style="color:#f59e0b;font-weight:700;font-size:12px">'
        f'{title}</div>'
        '<div style="color:#cbd5e1;font-size:12px;margin-top:3px">'
        f'{body}</div>'
        '</div>'
    )


_UNPRICED_BOX_TITLE = "⚠️ Sector weights may read low this run"

# SectorSetInApp (U2): the failed-read line for the owner's own sector settings
# (`sector_coverage.failed_read_notice`, plain text); one amber box, escaped here.
_OWNER_SECTORS_BOX_TITLE = "⚠️ Your own sector settings weren't read this run"


def _held_footer_html(lines: "list[str] | None") -> str:
    """WatchlistHeldSetIgnoresBroker B-f: one footer line per name a lane would have offered that
    Robinhood alone kept out ("Not a new buy: X. Robinhood showed ..."), plain text escaped here.
    It rides only on an email already being sent: never part of a send gate, a subject, a preview or
    a fingerprint. None / [] / non-strings render nothing."""
    out = "".join(
        f'<div style="margin-top:6px">{_html.escape(str(ln))}</div>'
        for ln in (lines or []) if isinstance(ln, str) and ln.strip())
    return out


def _owner_sectors_box(line: "str | None") -> str:
    """The amber box for `owner_sectors_line`, or "" when there is no line (None / blank)."""
    if not line or not str(line).strip():
        return ""
    from stock_analyzer.util import safe_html as _sh
    return _amber_box(_OWNER_SECTORS_BOX_TITLE, _sh(line))

# The exit box's disclosure when the list is shown but the check was only partly run.
_EXITS_PARTIAL_LINE = ("Some exit checks couldn't run or weren't freshly priced at this run; "
                       "the list above may be incomplete. Check 🏠 Home before buying.")


def render_daily_action_email(
    top_pick: "dict | None",
    exit_alerts: list[dict],
    other_picks: list[dict],
    built_at: str,
    book_drift: dict | None = None,
    macro_coverage_expired: "list[dict] | None" = None,
    exit_check_unavailable: bool = False,
    budget: "dict | None" = None,
    news_feed: "dict | None" = None,
    book_unpriced_line: "str | None" = None,
    exits_rechecked: bool = False,
    exits_partial: bool = False,
    wash_notes: "dict[str, str] | None" = None,
    watchlist_entries: "list[dict] | None" = None,
    still_ready: "list[dict] | None" = None,
    watchlist_state: "str | None" = None,
    entry_run: "dict | None" = None,
    fit_read: bool = True,
    beta_read: bool = True,
    gate_degraded: bool = False,
    subject_line: "str | None" = None,
    preview_text: "str | None" = None,
    new_tags: "dict[str, str] | None" = None,
    list_label: str = "this morning's emails",
    unchecked_names: "list[str] | None" = None,
    unchecked_budget_counts: bool = False,
    owner_sectors_line: "str | None" = None,
    scan_reach_line: "str | None" = None,
    movers_line: "str | None" = None,
    exit_note: "str | None" = None,
    slot_time: "str | None" = None,
    watchlist_held: "list[dict] | None" = None,
    held_footer_lines: "list[str] | None" = None,
) -> tuple[str, str]:
    """Return (subject, html_body) for the single-action morning email.

    Replaces the flat buy-list format with a priority-first layout:
      Section 1 (if any EXIT/TRIM signals from premarket run) — handle exits first
      Section 1a (if the exit-signal read itself failed) — "could not check" disclosure
      Section 1b (if book_drift shows real drift) — book-vs-broker disclosure
      Section 1c (if macro calendar is overdue) — macro coverage blind-spot
      Section 2 — the top scan pick (top composite go-verdict pick, full detail)
      Section 3 — other buys (C5c), a compact list: the Q-D call, then one row each with its entry R:R

    BuyWindowSplit 1c (one morning email): this is now THE morning email. The keyword
    arguments from `watchlist_entries` to `list_label` fold the Watchlist's newly Ready
    cards into it; every one defaults to "legacy", so `watchlist_state=None` renders the
    pick-only email exactly as before (apart from the "TOP SCAN PICK" label and the
    composite rounding of C4). Layout, top to bottom: hidden preheader, title, exits box,
    drift, macro coverage, the Watchlist unchecked box, ONE unpriced / degraded box, the
    budget banner, the top scan pick, the Watchlist lane (in the order given: 🏠 Home's lane
    order, C5b), the Still Ready line, other buys, the footer.
    `watchlist_state` ("ok" / "crashed" / "db_unavailable" / "transitions_unchecked", from
    `morning_email.watchlist_state`; or "render_crashed", passed only by the cron's
    render-crash fallback together with `unchecked_names` (the dropped Watchlist tickers)
    and `unchecked_budget_counts`): None = legacy, no lane section and no box; any other
    value turns the one-email layout on. `watchlist_entries` = the newly Ready cards;
    `still_ready` = the names that were also Ready yesterday (None = couldn't be checked: the
    box says it, never a second line). `entry_run`, `fit_read`, `beta_read` and
    `gate_degraded` come from the Watchlist payload (the footer's entry-check lines and
    the degraded box: that box wins over the plain unpriced box, which is appended to it).
    `subject_line` / `preview_text` (`morning_email.subject` / `.preview`): the subject
    when given (else the legacy subject) and the hidden inbox preview. `new_tags`
    {TICKER: "NEW SINCE 9:45 AM"} tags the pick and the cards a later-slot re-send adds;
    `list_label` words the budget banner ("this email" from the cron). `slot_time` (the run's ET
    clock, "9:45 AM", `budget_room.clock_et`) dates the "NOT A BUY AT 9:45 AM" header of a Watchlist
    card that is not a sized buy (EmailUnsizedReadyOpenNow); None reads "NOT A BUY TODAY".

    `exit_alerts` are rows from exit_signals (EXIT or TRIM tier only).
    `top_pick` is the highest-composite go-verdict pick, or None on a Watchlist-only day
    (the caller sends nothing when there is neither a pick nor a Watchlist card).
    `other_picks` are the remaining go-verdict picks (may be empty).
    `book_drift` is the verdict dict from broker_sync.decide_drift_banner, or
    None — see `_book_drift_banner` for when it renders (F-252 follow-up).
    `macro_coverage_expired` is from reference_shelf.expired_macro_series or
    None — see `_macro_coverage_banner` for when it renders.
    `exit_check_unavailable` — True when the caller's own exit_signals read
    failed (see `_resolve_exit_alerts_for_email` in cron_runner.py), so
    `exit_alerts` being empty here does NOT mean "checked, none found." Unlike
    `book_drift`'s None (mostly benign — not configured), a failed read here
    is unambiguous: exit_signals is written every premarket run for every
    held ticker, so this is always a genuine check failure, and this is the
    one email that also recommends deploying new capital — see
    `_exit_check_unavailable_banner` for when it renders (2026-09-24 app
    review, Top-5 #1 / A1).
    `book_unpriced_line` (buy-check C5, chunk A) -- `sector_unpriced.email_line`:
    when part of the book couldn't be priced this run, one amber box says names in
    that sector were held and the sector check ran on the rest. None (the default)
    renders nothing, exactly as before.
    `exits_rechecked` (protective-email Batch 1): True when `exit_alerts` is the
    09:45 re-check of the protective set (`protective_resend.exit_box_items`: each
    item has a `signal_type` label such as STOP BREACHED / EXIT / RISK-OFF TRIM /
    TRIM) rather than the 8am `exit_signals` rows; only the footer sentence about
    where the exits come from changes. False (the default) renders exactly as before.
    `exits_partial` (sell-cards Batch 3 fix round): True when `exit_alerts` is NON-empty
    but the caller couldn't vouch for the whole check (`exit_check_unavailable`: a raised
    engine leg, a partly priced book, an unreadable saved row). The exit box then carries
    one disclosure line ("the list above may be incomplete") and the footer says the
    checks are partial instead of "from the 8am premarket run" / "re-checked at this
    run's prices". False (the default) renders exactly as before.
    `wash_notes` (entry-holds A2-3): {TICKER: wash-sale note text} from
    `wash_sale_note`, one amber line under the #1 pick and under any other buy named
    in it; None / empty renders exactly as before.
    `owner_sectors_line` (SectorSetInApp, U2) -- `sector_coverage.failed_read_notice`: when
    the owner's own sector settings couldn't be read this run, one amber box above the
    other notices says the names not on the app's map fell back to Yahoo's label. Plain
    text, escaped here. None / blank (the default) renders exactly as before.
    `scan_reach_line` / `movers_line` (B2-lite C2) -- `cron_reach_lines.email_line` /
    `cron_reach_lines.MOVERS_LINE`: one small muted line each, just under the top-pick card
    (decision statements, not warning boxes): how many sector-scan names weren't ranked this
    run, and where the breakout movers are decided. Plain text, escaped here; never part of
    the subject or the preview. Both None / blank (the default) render exactly as before.
    `exit_note` (FixedPctTrimRepeatsAfterLog C2): one plain-text line printed once inside the
    exits box, after its items, escaped here (the app's statement that a trim was already
    followed or is held). With no exit items the note prints once as a neutral muted line (never
    the red box). None / blank (the default) renders exactly as before.
    `watchlist_held` (D1 C5, Q2 b): `email_held_list.listing`'s items, the 📋 names the email is not buying
    today (a card a check holds, a name 🏠 Grow Today holds, the names whose data couldn't be loaded, or
    the one line saying the list couldn't be built). They print as the LAST rows of the one 📋 group,
    after the entry cards and the Still Ready line, each with the call and reason it was given and its own
    pointer to 🏠 Grow Today: never a buy card's order, R:R, wash or chart lines. Display only: they are no
    part of the subject, the preview, the dedup or any send decision. None / [] (the default) renders
    exactly as before.
    `held_footer_lines` (WatchlistHeldSetIgnoresBroker B-f): `broker_held.email_lines`, one plain-text
    sentence per name the top pick's pool or the Watchlist lane would have offered that Robinhood alone
    kept out ("Not a new buy: X. Robinhood showed ..."). Printed in the footer of an email that is
    already being sent; never part of the subject, the preview, the dedup or any send decision. None /
    [] (the default) renders exactly as before.
    """
    from stock_analyzer.constants import SCAN_TOP_PICK_MIN_COMPOSITE

    _has_pick = isinstance(top_pick, dict)
    _tp     = top_pick if _has_pick else {}
    ticker  = _html.escape(str(_tp.get("ticker") or ""))
    comp    = _tp.get("composite_score")
    score   = _tp.get("score") or _tp.get("momentum_score")
    sector  = _html.escape(str(_tp.get("sector") or ""))
    thesis  = _html.escape(str(_tp.get("thesis") or ""))[:240]
    sz      = _tp.get("sizing")
    sz      = sz if isinstance(sz, dict) else {}
    _cap_note  = _sizing_cap_note(sz, budget)
    day     = _tp.get("day_change")

    is_high_conviction = (comp or 0) >= SCAN_TOP_PICK_MIN_COMPOSITE

    # Subject — includes exit ticker(s) when exits need attention first
    exit_tickers = [_html.escape(str(a.get("ticker") or "")) for a in exit_alerts if a.get("ticker")]
    if subject_line:
        subject = subject_line
    elif exit_tickers and ticker:
        subject = f"DRISHTA · Exit {exit_tickers[0]} + Enter {ticker}"
    elif ticker and comp is not None:
        subject = f"DRISHTA · Act on {ticker} — {composite_score_text(comp)}/100"
    elif _has_pick:
        subject = f"DRISHTA · Morning action: {ticker}"
    else:
        subject = "DRISHTA · Morning action"

    # ── Section 1: exit alerts (if any) ──────────────────────────────────────
    exit_html = ""
    if exit_alerts:
        rows = []
        for a in exit_alerts:
            t    = _html.escape(str(a.get("ticker") or ""))
            tier = _html.escape(str(a.get("signal_type") or ""))
            # FixedPctTrimRepeatsAfterLog C2: a part-followed trim says how many shares are left
            _tr = a.get("trim_rest")
            if tier == "TRIM" and isinstance(_tr, int) and not isinstance(_tr, bool) and _tr >= 1:
                tier = f"TRIM {_tr} more"
            pnl  = a.get("pnl_pct")
            dd   = a.get("dd_from_peak_pct")
            # `x == x` is False for NaN: a NULL read back from the DB can arrive as NaN
            pnl_str = f"{float(pnl):+.1f}% P&L" if pnl is not None and pnl == pnl else ""
            dd_str  = f"{float(dd):.1f}% from peak" if dd is not None and dd == dd else ""
            detail  = "  ·  ".join(x for x in [pnl_str, dd_str] if x)
            # B1: a watch-the-close stop is not yet a sale, so amber rather than the exit red
            color   = ("#f59e0b" if tier == _html.escape(_pr_watch_box_label())
                       else "#ef4444" if tier in ("EXIT", "STOP BREACHED") else "#f97316")
            rows.append(
                f"<div style='margin:3px 0'>"
                f"<span style='color:{color};font-weight:700'>{tier}</span>"
                f"&nbsp;&nbsp;<span style='color:#f1f5f9;font-weight:700'>{t}</span>"
                + (f"&nbsp;&nbsp;<span style='color:#9ca3af;font-size:12px'>{_html.escape(detail)}</span>"
                   if detail else "")
                + "</div>"
            )
        if exits_partial:
            rows.append(
                "<div style='margin:8px 0 0 0;color:#fbbf24;font-size:12px'>"
                + _html.escape(_EXITS_PARTIAL_LINE) + "</div>"
            )
        if isinstance(exit_note, str) and exit_note.strip():
            rows.append(
                "<div style='margin:8px 0 0 0;color:#9ca3af;font-size:12px'>"
                + _html.escape(exit_note.strip()) + "</div>"
            )
        exit_html = f"""
        <div style="border-left:4px solid #ef4444;background:#1c0a0a;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:0 0 16px 0;font-family:Arial,Helvetica,sans-serif">
          <div style="color:#ef4444;font-weight:700;font-size:12px;letter-spacing:.3px;margin-bottom:6px">
            ⚠️ HANDLE EXITS BEFORE ENTERING NEW POSITIONS
          </div>
          {''.join(rows)}
        </div>"""
    elif exit_check_unavailable:
        # exit_alerts is empty here for a DIFFERENT reason than "checked, none
        # found" -- the read itself failed. Rendering nothing would be the
        # fabricated all-clear this fix exists to close (2026-09-24 app
        # review, A1): this is the one email that also tells the user to
        # deploy new capital, so its absence must never be read as "no exits
        # to handle."
        exit_html = _exit_check_unavailable_banner()
    if not exit_alerts and isinstance(exit_note, str) and exit_note.strip():
        # no items to hang the note on: the app's statement that a trim was already followed or
        # is held is one neutral muted line, never the red exits box (nothing is being flagged)
        exit_html += (
            '<div style="font-family:Arial,Helvetica,sans-serif;margin:0 0 16px 0;'
            f'color:#9ca3af;font-size:12px">{_html.escape(exit_note.strip())}</div>')

    # ── Section 1b: book-vs-broker drift disclosure (if any) ─────────────────
    drift_html = _book_drift_banner(book_drift)

    # ── Section 1c: macro calendar blind-spot (if any) ────────────────────────
    macro_cov_html = _macro_coverage_banner(macro_coverage_expired)

    # ── Section 1d: daily new-position budget status (top of the picks) ───────
    budget_html = _budget_banner(budget, list_label)
    # ONE unpriced / degraded box. When the Watchlist ran clean (`ok`) and shows cards, its
    # degraded wording (fit / beta leg missing) wins and the book-unpriced line is appended
    # to it; otherwise the plain unpriced box, as before 1c.
    _wl_entries = list(watchlist_entries) if watchlist_entries else []
    _held_items = list(watchlist_held) if watchlist_held else []
    if watchlist_state == "ok" and _wl_entries:
        _notice_html = _watchlist_degraded_html(
            gate_degraded, fit_read, beta_read, book_unpriced_line, scope_note=_has_pick)
    elif book_unpriced_line:
        _notice_html = _amber_box(_UNPRICED_BOX_TITLE, _html.escape(str(book_unpriced_line)))
    else:
        _notice_html = ""
    # The Watchlist part could not be checked: say so above the buy cards (the pick is
    # never withheld by it).
    _unchecked = morning_email.unchecked_box(
        watchlist_state, unchecked_names, unchecked_budget_counts)
    unchecked_html = (_amber_box(_html.escape(_unchecked[0]), _html.escape(_unchecked[1]))
                      if _unchecked else "")
    # HeldDayEmailBuyWords (owner 2026-12-29): the call each part states. The top pick is a buy only with
    # a morning order line (`email_day_call.pick_call`, a 📋 card's own branch); the OTHER picks are
    # decided one by one on their budget-adjusted size and grouped by call; the Still Ready line follows
    # the day's room after every other pick is sized. ONE pointer under the banner when any of those is
    # not a buy (the 📋 cards keep their own).
    _pick_call = email_day_call.pick_call(top_pick, budget) if _has_pick else None
    _other_groups = email_day_call.other_groups(other_picks, budget, slot_time)
    _sr_has_names = watchlist_state is not None and morning_email.still_ready_parts(still_ready) is not None
    _sr_tail = email_day_call.still_ready_tail(still_ready, budget, slot_time) if _sr_has_names else None
    _part_kinds = (([_pick_call["kind"]] if _pick_call else [])
                   + [g["kind"] for g in _other_groups]
                   + ([email_day_call.day_call(budget, slot_time)["kind"]] if _sr_has_names else []))
    _pointer_html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;color:#cbd5e1;font-size:12px;'
        f'margin:0 0 12px 0">{_html.escape(morning_email.DAY_CALLS_POINTER)}</div>'
        if email_day_call.needs_pointer(_part_kinds) else "")
    budget_html = (_owner_sectors_box(owner_sectors_line) + unchecked_html + _notice_html + budget_html
                   + _pointer_html)

    # ── Section 2: the top scan pick card ─────────────────────────────────────
    score_bits = []
    if score  is not None: score_bits.append(f"Momentum {float(score):.0f}")
    if comp   is not None: score_bits.append(f"Composite <b style='color:#e5e7eb'>{composite_score_text(comp)}/100</b>")
    if day    is not None and float(day) >= 4:
        score_bits.append(f"<b style='color:#22c55e'>+{float(day):.1f}% today</b>")
    score_str = "  ·  ".join(score_bits)

    # PickZoneGuardEmailOnly (owner 2026-12-28, E): the pick's price is ONE decision line from
    # `pick_order` (both band bounds, the stop, the date), shared with 🏠 Grow Today and the 11:30
    # card. With no honest order line (no size, or the size's price outside the band) the card
    # prints no "Buy" / "stop" line at all; its hold notes stay.
    act_str = pick_order.order_text(
        pick_order.order_line(sz, mode=pick_order.MORNING),
        day=pick_order.day_of(built_at)) or ""

    conviction_badge = (
        "<span style='color:#22c55e;font-weight:700'>HIGH CONVICTION</span>"
        if is_high_conviction else
        "<span style='color:#fbbf24;font-weight:700'>MODERATE</span>"
    )

    # "TOP SCAN PICK" (1c; was "#1 ENTRY TODAY"): says where the name came from, not that
    # it outranks a Watchlist name. A later-slot re-send tags a new pick on the same line.
    _pick_tag = (new_tags or {}).get(str(_tp.get("ticker") or "").strip().upper())
    _pick_tag_html = (
        '<span style="color:#38bdf8;font-weight:700">&nbsp;·&nbsp;'
        f'{_html.escape(str(_pick_tag))}</span>' if _pick_tag else '')
    top_card = "" if not _has_pick else f"""
    <div style="border-left:4px solid {'#22c55e' if is_high_conviction else '#fbbf24'};
                background:#1c1917;border-radius:0 6px 6px 0;
                padding:14px 16px;margin:0 0 6px 0;font-family:Arial,Helvetica,sans-serif">
      <div style="color:#9ca3af;font-size:11px;font-weight:600;letter-spacing:.4px;margin-bottom:4px">
        TOP SCAN PICK · {conviction_badge}{_pick_tag_html}
      </div>
      <div style="color:#f9fafb;font-size:22px;font-weight:700;margin-bottom:2px">
        {ticker}
        {f'<span style="color:#9ca3af;font-size:14px;font-weight:400"> · {sector}</span>' if sector else ''}
      </div>
      {f'<div style="color:#cbd5e1;font-size:13px;margin-bottom:6px">{score_str}</div>' if score_str else ''}
      {f'<div style="color:#f1f5f9;font-size:14px;font-weight:600;margin-bottom:3px">→ {_html.escape(act_str)}</div>' if act_str else ''}
      {f'<div style="color:#a8a29e;font-size:12px">{thesis}</div>' if thesis else ''}
      {_cap_note}{_rr_line_html(_tp)}{_price_unchecked_line_html(_tp)}{_wash_note_html(wash_notes, _tp.get("ticker"))}
    </div>"""
    if _has_pick and _pick_call["kind"] != email_day_call.KIND_BUY:
        # not a buy (a hold, an F-255 no-size cause) or no decision (a check that couldn't run): the card
        # states that call and Home's line, never the conviction badge, the thesis or a cap note
        top_card = _pick_non_buy_html(_tp, _pick_call, ticker, sector, score_str, slot_time,
                                      _pick_tag_html, wash_notes)

    # ── Section 2a: the scan's reach + where the movers are decided (B2-lite C2) ──
    # Small muted lines under the pick card; "" when neither is given (byte-identical output).
    _reach_html = "".join(
        '<div style="font-family:Arial,Helvetica,sans-serif;margin:4px 0 0 0;'
        f'color:#9ca3af;font-size:12px">{_html.escape(str(_ln))}</div>'
        for _ln in (scan_reach_line, movers_line) if _ln and str(_ln).strip())

    # ── Section 2b: the Watchlist's newly Ready cards + the Still Ready line ───
    # Only in the one-email layout (`watchlist_state` given). The cards render in the order given
    # (the cron sorts them into 🏠 Home's lane order, `morning_email.watchlist_order`, C5b); a name a
    # later-slot re-send adds keeps its place and carries the NEW SINCE tag on its card.
    watchlist_html = ""
    if watchlist_state is not None:
        _tags_up = {str(k).strip().upper(): v for k, v in (new_tags or {}).items()}
        if _wl_entries or _held_items:
            # Neutral label (owner 2026-12-29, EmailUnsizedReadyOpenNow): each card states its own
            # decision (a buy with its order line, "not a buy today", "no decision"), so the block
            # never says "ready to enter" above a card that isn't one. 🏠 Home's own label. D1 C5: the
            # count is every name the block lists (the entry cards plus the held rows).
            watchlist_html += (
                '<div style="font-family:Arial,Helvetica,sans-serif;color:#6b7280;font-size:12px;'
                'font-weight:700;letter-spacing:.4px;margin:18px 0 8px 0;'
                'border-top:1px solid #292524;padding-top:12px">'
                f'📋 FROM YOUR WATCHLIST ({len(_wl_entries) + _held_names_count(_held_items)})</div>')
        if _wl_entries:
            watchlist_html += "".join(
                _watchlist_card_html(
                    e, budget, wash_notes,
                    new_tag=_tags_up.get(str(e.get("ticker") or "").strip().upper()),
                    built_at=built_at, slot_time=slot_time)
                for e in _wl_entries)
        _sr = morning_email.still_ready_parts(still_ready, tail=_sr_tail)
        if _sr is not None:
            watchlist_html += (
                '<div style="font-family:Arial,Helvetica,sans-serif;margin:4px 0 0 0;'
                'color:#9ca3af;font-size:12px">'
                f"{_html.escape(_sr[0])}<span style='color:#e5e7eb;font-weight:600'>"
                f"{_html.escape(_sr[1])}</span>{_html.escape(_sr[2])}</div>")
        # D1 C5: the held rows are the LAST rows of the 📋 group (after every card and the Still Ready line)
        watchlist_html += "".join(_watchlist_held_html(it, slot_time) for it in _held_items)

    # ── Section 3: the OTHER Grow Today picks (compact; C5c, HeldDayEmailBuyWords) ──────────────────
    # Grow Today's own Go picks after the #1 pick, decided one by one on their budget-adjusted size and
    # grouped by call (`email_day_call.other_groups`): the buys keep the Q-D line (a buy, unsized here:
    # 🏠 Grow Today states its size), every other group states "NOT A BUY AT 9:45 AM" / "NO DECISION"
    # and Home's line once. The title never states a call. Each row carries Grow's entry R:R line (the
    # same helper the top pick uses) and its wash note.
    other_html = ""
    if _other_groups:
        def _other_row(p: dict) -> str:
            t2   = _html.escape(str(p.get("ticker") or ""))
            c2   = p.get("composite_score")
            s2   = _html.escape(str(p.get("sector") or ""))
            return (
                f"<div style='margin:4px 0;color:#d1d5db;font-size:13px'>"
                f"<span style='color:#e5e7eb;font-weight:600'>{t2}</span>"
                + (f"&nbsp;—&nbsp;composite {composite_score_text(c2)}" if c2 is not None else "")
                + (f"&nbsp;·&nbsp;<span style='color:#9ca3af'>{s2}</span>" if s2 else "")
                + "</div>"
                + _rr_line_html(p)
                + _wash_note_html(wash_notes, p.get("ticker"))
            )

        _other_parts = []
        for _g in _other_groups:
            if _g["kind"] == email_day_call.KIND_BUY:
                _head = ('<div style="color:#9ca3af;font-size:12px;margin-bottom:6px">'
                         f'{_html.escape(_g["line"])}</div>')
            else:
                _acc = _NON_BUY_ACCENT["amber" if _g["kind"] == email_day_call.KIND_NOT_TODAY else "grey"]
                _head = ('<div style="color:#9ca3af;font-size:12px;margin-bottom:6px">'
                         f'<span style="color:{_acc};font-weight:700">{_html.escape(_g["label"])}</span>'
                         f' — 📐 {_html.escape(str(_g["line"]))}</div>')
            _other_parts += [_head, "".join(_other_row(p) for p in _g["picks"])]
        _other_body = "\n          ".join(_other_parts)
        other_html = f"""
        <div style="border-top:1px solid #292524;margin-top:14px;padding-top:10px;
                    font-family:Arial,Helvetica,sans-serif">
          <div style="color:#6b7280;font-size:11px;font-weight:600;letter-spacing:.3px;margin-bottom:6px">
            {_html.escape(morning_email.OTHER_PICKS_TITLE)}
          </div>
          {_other_body}
        </div>"""

    # Footer basis line: must stay TRUE for what actually gated this specific
    # pick. A stock pick clears a momentum gate AND the sector/concentration/
    # macro checks; an ETF pick (ETF-support Phase 2b) has no momentum score
    # and runs NO sector gate at all (its card shows "Other" sector by
    # design) — claiming either check ran for an ETF pick would be false.
    _top_is_etf = _tp.get("asset_type") == "etf"
    if not _has_pick:
        # A Watchlist-only day: no pick, so no pick-basis sentence (the Watchlist sentence
        # below says what its names cleared).
        _footer_basis = ""
    elif _top_is_etf:
        # ETF headlines never reach the Skip's news input, so the check is not
        # applied to ETF picks at all (and pick_news_note is not consulted).
        _footer_basis = (
            "Composite confirms the pick; AUM, macro, and same-index-duplicate "
            "checks cleared. Negative-news check isn't applied to ETF picks yet."
        )
    else:
        from stock_analyzer.news_feed import pick_news_note as _pick_news_note
        _news_note = _pick_news_note(news_feed, _tp.get("ticker"))
        if _news_note:
            # The negative-news check didn't run: don't list it as cleared.
            _footer_basis = (
                "Composite + momentum both confirm the top scan pick; the tone, "
                "sector, concentration and macro checks cleared. "
                f"{_html.escape(_news_note)}"
            )
        else:
            _footer_basis = (
                "Composite + momentum both confirm the top scan pick; the tone, "
                "sector, concentration, macro and negative-news checks cleared."
            )

    # One-email layout: what the Watchlist names cleared, then the entry-check disclosure
    # lines (tone / macro / trades / trend reads) the standalone Watchlist email carried.
    _footer_lead = _footer_basis
    _entry_footer_html = ""
    if watchlist_state is not None and (_wl_entries or _held_items):
        if _wl_entries:
            # D1 C5: beside held rows the sentence names the entry cards, so it never reads as covering a
            # held name (which did not clear the ENTER NOW checks); with none it is the unchanged text.
            _cleared = (
                "📋 Watchlist names cleared the same ENTER NOW checks 📋 Watchlist applies "
                "(score, entry zone, risk/reward, portfolio fit); you hold none of them."
                if not _held_items else
                "📋 Watchlist names "
                + ", ".join(_html.escape(str(e.get("ticker") or "").strip()) for e in _wl_entries)
                + " cleared the same ENTER NOW checks 📋 Watchlist applies "
                "(score, entry zone, risk/reward, portfolio fit); you hold none of the names listed.")
            _footer_lead = (_footer_lead + " " if _footer_lead else "") + _cleared
        # C5d: the one pointer to the live re-check (Home's lane), shown only with Watchlist cards or
        # held rows; the entry-check disclosure lines stay tied to the entry cards
        _entry_footer_html = (
            f'<div style="margin-top:6px">{_html.escape(morning_email.WATCHLIST_RECHECK_LINE)}</div>'
            + ("".join(
                f'<div style="margin-top:6px">{_html.escape(ln)}</div>'
                for ln in email_footer_lines(entry_run)) if _wl_entries else ""))

    if exits_partial and exit_alerts:
        _exit_source = ("Exit and stop checks shown above are partial (some could not run or "
                        "were not freshly priced), so the list may be incomplete;")
    else:
        _exit_source = ("Exit and stop checks shown above were re-checked at this run's prices;"
                        if exits_rechecked else
                        "Exit signals\n          shown above are from the 8am premarket run;")

    _preheader_html = (
        '<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">'
        f'{_html.escape(str(preview_text))}</div>' if preview_text else '')
    _title_tail = "today's calls in one email" if watchlist_state is not None else "one decisive call"
    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto">
        {_preheader_html}<div style="font-family:Arial,Helvetica,sans-serif;color:#f9fafb;font-size:18px;
                    font-weight:700;margin-bottom:2px">DRISHTA · Morning Action Brief</div>
        <div style="font-family:Arial,Helvetica,sans-serif;color:#9ca3af;font-size:12px;
                    margin-bottom:16px">
          {_html.escape(_fmt_built_at(built_at))} ET · {_html.escape(_title_tail)}
        </div>
        {exit_html}
        {drift_html}
        {macro_cov_html}
        {budget_html}
        {top_card}{_reach_html}{watchlist_html}
        {other_html}
        <div style="font-family:Arial,Helvetica,sans-serif;color:#6b7280;font-size:11px;
                    margin-top:18px;border-top:1px solid #292524;padding-top:10px">
          {_footer_lead} {_exit_source} open the app for full context.{_entry_footer_html}{_held_footer_html(held_footer_lines)}
        </div>
        {_budget_save_failed_footer(budget)}
      </div>
    """)
    return subject, body


def render_intraday_entry_email(
    entries: list[dict],
    spy_drop: float | None,
    built_at: str,
    book_drift: dict | None = None,
    macro_coverage_expired: "list[dict] | None" = None,
    budget: "dict | None" = None,
    excluded: "list[dict] | None" = None,
    book_unpriced_line: "str | None" = None,
    wash_notes: "dict[str, str] | None" = None,
    owner_sectors_line: "str | None" = None,
    held_footer_lines: "list[str] | None" = None,
) -> tuple[str, str]:
    """Return (subject, html_body) for the intraday pullback entry-window email.

    `entries` are qualifying picks enriched with intraday_drop_pct, current_price,
    open_price, stop_distance_pct from intraday_entry.compute_intraday_entries().
    Non-empty guaranteed by caller. `excluded` is that function's excluded list
    (below_stop / stop_unknown / no_price / chart_held / chart_unread); when non-empty each name gets a
    footer line (G-35: an exclusion is never silent in an email that goes out
    anyway). `spy_drop` is SPY's intraday drop (negative float) or None.
    `book_drift` is the verdict dict from broker_sync.decide_drift_banner, or
    None — see `_book_drift_banner` for when it renders (F-252 follow-up).
    `macro_coverage_expired` is from reference_shelf.expired_macro_series or
    None — see `_macro_coverage_banner` for when it renders.
    `book_unpriced_line` (IntradayNoUnpricedLine) -- `sector_unpriced.email_line`,
    rendered as in the 09:45 emails; None / empty (the default) renders nothing.
    `wash_notes` (entry-holds A2-3): {TICKER: wash-sale note text}; one amber line under
    each entry named in it. None / empty renders exactly as before.
    `owner_sectors_line` (SectorSetInApp, U2): the same one amber box as in the morning email
    (`sector_coverage.failed_read_notice`, plain text, escaped here); None / blank renders
    nothing.
    `held_footer_lines` (WatchlistHeldSetIgnoresBroker B-f): the same footer sentences as the morning
    email (`broker_held.email_lines`); printed in the footer of this already-sent email, never part of
    the subject or the dedup fingerprint. None / [] renders exactly as before.
    """
    n = len(entries)
    top = entries[0]
    top_ticker = _html.escape(str(top.get("ticker") or ""))
    subject = (f"DRISHTA · Entry window: {top_ticker} down {abs(top.get('intraday_drop_pct', 0)):.1f}% from open"
               if n == 1 else
               f"DRISHTA · {n} entry windows now — {top_ticker} leads")

    cards = []
    for e in entries:
        ticker = _html.escape(str(e.get("ticker") or ""))
        drop   = e.get("intraday_drop_pct")
        cur    = e.get("current_price")
        opn    = e.get("open_price")
        comp   = e.get("composite_score")
        sector = _html.escape(str(e.get("sector") or ""))
        sz     = e.get("sizing") or {}
        # The stop the 11:30 check actually used (an ETF's is measured from the
        # open); older callers / entries without it fall back to the pick's own.
        _stop  = e.get("stop") if e.get("stop") is not None else sz.get("stop")
        _cap_note = _sizing_cap_note(sz, budget)
        # An intraday allocation always means "a size was shown to you": every
        # entry whose budget-adjusted sizing still carries shares (sized /
        # partial / reserved) shows them. PickZoneGuardEmailOnly (owner 2026-12-28, E): the size
        # line is `pick_order`'s 11:30 order ("at $hi or less, while above the $stop stop"), the
        # same helper as the morning card and 🏠 Grow Today. Exhausted / unknown / F-255 no-size
        # markers have no `shares` key and keep their notes instead (no order line at all).
        size_str = pick_order.order_text(
            pick_order.order_line(sz, mode=pick_order.PULLBACK, stop=_stop),
            day=pick_order.day_of(built_at)) or ""

        price_line = ""
        if cur is not None and opn is not None and drop is not None:
            _drop_f, _cur_f, _opn_f = float(drop), float(cur), float(opn)
            price_line = f"<b style='color:#f87171'>{_drop_f:.1f}%</b> from open (${_opn_f:.2f}) → now <b style='color:#e5e7eb'>${_cur_f:.2f}</b>"

        entry_bits = []
        if _stop is not None:
            _sd = e.get("stop_distance_pct")
            entry_bits.append(
                f"stop ${float(_stop):.2f}"
                + ("" if _sd is None else
                   " (<0.1% below now)" if float(_sd) < 0.1 else f" ({float(_sd):.1f}% below now)"))
        entry_str = "  ·  ".join(entry_bits)

        cards.append(f"""
        <div style="border-left:4px solid #22c55e;background:#1c1917;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:0 0 10px 0;font-family:Arial,Helvetica,sans-serif">
          <div style="color:#22c55e;font-weight:700;font-size:13px;letter-spacing:.3px">
            📉 PULLBACK ENTRY WINDOW &nbsp;·&nbsp; <span style="color:#e5e7eb">{ticker}</span>
            {f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;{sector}</span>' if sector else ''}
            {f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;composite {composite_score_text(comp)}/100</span>' if comp is not None else ''}
          </div>
          {f'<div style="color:#f1f5f9;font-size:14px;margin-top:6px">{price_line}</div>' if price_line else ''}
          {f'<div style="color:#cbd5e1;font-size:12px;margin-top:4px">{_html.escape(entry_str)}</div>' if entry_str else ''}
          {f'<div style="color:#f1f5f9;font-size:14px;margin-top:6px"><b style="color:#22c55e">→</b> {_html.escape(size_str)}</div>' if size_str else ''}
          {_cap_note}{_rr_line_html(e)}{_price_unchecked_line_html(e)}{_wash_note_html(wash_notes, e.get("ticker"))}
        </div>""")

    spy_line = ""
    if spy_drop is not None:
        spy_line = f"SPY {float(spy_drop):+.1f}% intraday — broad market not in freefall."

    drift_html    = _book_drift_banner(book_drift)
    macro_cov_html = _macro_coverage_banner(macro_coverage_expired)
    budget_html    = _budget_banner(budget, "this email")
    if book_unpriced_line:
        budget_html = (_amber_box(_UNPRICED_BOX_TITLE, _html.escape(str(book_unpriced_line)))
                       + budget_html)
    budget_html = _owner_sectors_box(owner_sectors_line) + budget_html

    # Names left out of this email, one line each (G-35). Only rendered when
    # given: the email exists because another name is an entry.
    _ex_lines = []
    for _x in (excluded or []):
        _xt = _html.escape(str(_x.get("ticker") or ""))
        _why = _x.get("why")
        _xc, _xs = _x.get("current_price"), _x.get("stop")
        if _why == "below_stop" and _xc is not None and _xs is not None:
            _src = ("measured from today's open" if _x.get("stop_basis") == "open"
                    else "this morning's pick set")
            _ex_lines.append(f"Not an entry: {_xt} is now ${float(_xc):.2f}, below the "
                             f"${float(_xs):.2f} stop {_src}.")
        elif _why == "no_price":
            _ex_lines.append(f"Not checked: {_xt} had no live price at this run.")
        elif _why == "unreadable":
            _ex_lines.append(f"Not checked: {_xt}'s pick couldn't be read at this run.")
        elif _why == "no_size":
            _ex_lines.append(f"Not an entry: {_xt} had no share size this morning, "
                             "so no entry is sent.")
        elif _why == "chart_held":
            # D1 C3: the reason already ends with the clearing clause (own chart reads EXIT ...)
            _xr = _html.escape(str(_x.get("reason") or "its own chart reads EXIT"))
            _ex_lines.append(f"Not an entry: {_xt}, {_xr}.")
        elif _why == "chart_unread":
            _ex_lines.append(f"Not an entry: {_xt}'s own chart couldn't be read at this run, "
                             "so no entry is sent.")
        else:
            _ex_lines.append(f"Not an entry: {_xt} has no stop from this morning's pick, "
                             "so no entry is sent.")
    excluded_html = ""
    if _ex_lines:
        excluded_html = (
            '<div style="font-family:Arial,Helvetica,sans-serif;color:#fbbf24;font-size:12px;'
            'margin:10px 0 0 0">' + "<br>".join(_ex_lines) + "</div>")

    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto">
        <div style="font-family:Arial,Helvetica,sans-serif;color:#f9fafb;font-size:18px;
                    font-weight:700;margin-bottom:2px">DRISHTA · Intraday Entry Window</div>
        <div style="font-family:Arial,Helvetica,sans-serif;color:#9ca3af;font-size:12px;
                    margin-bottom:16px">
          {_html.escape(_fmt_built_at(built_at))} ET
          {f'&nbsp;·&nbsp;{_html.escape(spy_line)}' if spy_line else ''}
        </div>
        {drift_html}
        {macro_cov_html}
        {budget_html}
        {''.join(cards)}
        {excluded_html}
        {_budget_save_failed_footer(budget)}
        <div style="font-family:Arial,Helvetica,sans-serif;color:#6b7280;font-size:11px;
                    margin-top:18px;border-top:1px solid #292524;padding-top:10px">
          These names passed today's buy checks (composite score, market tone, sector cap,
          macro events, news, earnings, portfolio beta) and are still above each pick's stop.
          The intraday dip may offer a better entry price than the morning scan's open.{_held_footer_html(held_footer_lines)}
        </div>
      </div>
    """)
    return subject, body


def _email_md_inline(text: str) -> str:
    """Escape for HTML, then convert **bold** and *italic* markdown to inline
    HTML. Order is load-bearing (matches util.md_bold_to_html): escape FIRST
    so `**`/`*` markers (no HTML metacharacters) survive intact, then convert
    — converting first would let the escape mangle the tags just produced.
    2026-09-01 audit finding: this ran on raw `text` with no escaping."""
    text = _html.escape(text, quote=True)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*([^*\s][^*]*?)\*",  r"<em>\1</em>",      text)
    return text


# The weekly debrief email's section accent colours (left-border strip). Section 4 and
# Patterns each have a current and an "(old wording)" heading (debrief_standing); every
# variant keeps its section's colour.
DEBRIEF_SECTION_COLOURS = {
    "What happened":       "#3b82f6",   # blue
    "Decisions you made":  "#8b5cf6",   # purple
    _ds.HEADING_PATTERNS:                    "#f59e0b",   # amber
    _ds.HEADING_PATTERNS + _ds.OLD_SUFFIX:   "#f59e0b",
    _ds.HEADING_STANDING:                    "#10b981",   # green
    _ds.HEADING_OLD_WATCH:                   "#10b981",
    _ds.HEADING_OLD_WATCH + _ds.OLD_SUFFIX:  "#10b981",
}


def _email_section(title: str, content: str, section_colours: dict) -> str:
    """Render one named section block for DRISHTA HTML emails."""
    if not content:
        return ""
    accent = section_colours.get(title, "#6b7280")
    parts: list[str] = []
    in_list = False
    for ln in content.split("\n"):
        stripped = ln.strip()
        if stripped.startswith(("• ", "- ", "* ")):
            item = _email_md_inline(stripped[2:])
            if not in_list:
                parts.append("<ul style='margin:8px 0;padding-left:20px;color:#374151'>")
                in_list = True
            parts.append(f"<li style='margin:6px 0;line-height:1.55;color:#374151'>{item}</li>")
        else:
            if in_list:
                parts.append("</ul>")
                in_list = False
            if stripped:
                parts.append(
                    f"<p style='margin:6px 0;color:#374151;line-height:1.6'>"
                    f"{_email_md_inline(stripped)}</p>"
                )
    if in_list:
        parts.append("</ul>")
    body = "\n".join(parts)
    return (
        f"<div style='margin:20px 0;background:#ffffff;border-radius:8px;"
        f"border:1px solid #e5e7eb;border-left:4px solid {accent};overflow:hidden'>"
        f"<div style='padding:10px 16px 8px;background:#f9fafb;"
        f"border-bottom:1px solid #e5e7eb'>"
        f"<span style='font-weight:700;font-size:0.85em;color:{accent};"
        f"text-transform:uppercase;letter-spacing:0.06em'>{title}</span></div>"
        f"<div style='padding:14px 16px;font-size:0.9em'>{body}</div>"
        f"</div>"
    )


_WATCHLIST_BOX_SCOPE = ("This box is about the 📋 Watchlist names below, not the top scan "
                        "pick. ")


def _watchlist_degraded_html(gate_degraded: bool, fit_read: bool, beta_read: bool,
                             unpriced_line: "str | None", scope_note: bool = False) -> str:
    """The Watchlist part's ONE amber box: the portfolio-fit / beta degraded wording when
    a leg could not run (`gate_degraded`, or `fit_read` / `beta_read` False), with the
    book-unpriced line appended to its body (never a second box); the unpriced box alone
    when only the book is partly unpriced; "" when neither. Shared by
    `render_watchlist_entries_email` and the one morning email. `scope_note` (the one
    morning email only) opens the degraded body with a line saying the box is about the
    Watchlist names below, not the top scan pick; it makes no claim about the pick's own
    checks (an ETF pick runs no sector gate)."""
    degraded_html = ""
    _unpriced_esc = _html.escape(str(unpriced_line)) if unpriced_line else ""
    if not (gate_degraded or not fit_read or not beta_read) and _unpriced_esc:
        degraded_html = _amber_box(_UNPRICED_BOX_TITLE, _unpriced_esc)
    if gate_degraded or not fit_read or not beta_read:
        if not fit_read:
            _deg_title = '⚠️ Portfolio fit checks unavailable this run'
            _deg_body = (
                "Your holdings couldn't be loaded or priced for this run, so neither the "
                "sector-concentration check nor the portfolio-beta check ran on "
                "these names. Treat them as not checked against your book."
            )
        else:
            _deg_title = '⚠️ Portfolio-beta fit check unavailable this run'
            _deg_body = (
                'The concentration/sector check below still applied — only the '
                'portfolio-beta leg could not be computed headlessly this run.'
            )
        if scope_note:
            _deg_body = f"{_WATCHLIST_BOX_SCOPE}{_deg_body}"
        if _unpriced_esc:
            _deg_body = f"{_deg_body} {_unpriced_esc}"
        degraded_html = _amber_box(_deg_title, _deg_body)
    return degraded_html


_NON_BUY_ACCENT = {"amber": "#f59e0b", "grey": "#9ca3af"}


def _pick_non_buy_html(tp: dict, call: dict, ticker: str, sector: str, score_str: str,
                       slot_time, pick_tag_html: str, wash_notes) -> str:
    """The top scan pick's card when it is not a buy (HeldDayEmailBuyWords): a header that states the
    call ("TOP SCAN PICK · NOT A BUY AT 9:45 AM", amber, or "· NO DECISION", grey; the clock is the
    run's ET clock, "NOT A BUY TODAY" without one), the ticker, sector and measured score line, ONE
    decision line (🏠 Home's own pick-card note, `call["line"]`) and an allowlist (R:R, "Not checked", the
    wash note). Never the conviction badge, an order line, the thesis or a cap note: those are a buy's.
    `ticker` / `sector` / `score_str` arrive already escaped / built by the caller; the call's text and
    the clock are escaped here."""
    from stock_analyzer.util import safe_html as _sh
    accent = _NON_BUY_ACCENT.get(call["tone"], "#9ca3af")
    label = email_day_call.header_label(call["kind"], slot_time)
    return f"""
    <div style="border-left:4px solid {accent};
                background:#1c1917;border-radius:0 6px 6px 0;
                padding:14px 16px;margin:0 0 6px 0;font-family:Arial,Helvetica,sans-serif">
      <div style="color:{accent};font-size:11px;font-weight:600;letter-spacing:.4px;margin-bottom:4px">
        TOP SCAN PICK · {_sh(label)}{pick_tag_html}
      </div>
      <div style="color:#f9fafb;font-size:22px;font-weight:700;margin-bottom:2px">
        {ticker}
        {f'<span style="color:#9ca3af;font-size:14px;font-weight:400"> · {sector}</span>' if sector else ''}
      </div>
      {f'<div style="color:#cbd5e1;font-size:13px;margin-bottom:6px">{score_str}</div>' if score_str else ''}
      <div style="color:#f1f5f9;font-size:13px;margin-top:6px">📐 {_sh(call["line"])}</div>
      {_rr_line_html(tp)}{_price_unchecked_line_html(tp)}{_wash_note_html(wash_notes, tp.get("ticker"))}
    </div>"""


def _held_names_count(items) -> int:
    """How many names the held rows list: a card or grow row counts 1, the grouped "unbuilt" row counts
    its tickers, the "unlisted" row none."""
    n = 0
    for it in items:
        if isinstance(it, dict):
            t = it.get("tickers")
            n += len(t) if isinstance(t, (list, tuple)) else 0
    return n


def _watchlist_held_html(item: dict, slot_time) -> str:
    """One held row of the 📋 group (D1 C5): a name the email is not buying today. A card / grow row
    renders through the not-a-buy shell with its own call and pointer and none of the buy card's
    extras; the "unbuilt" row is the same shell headed "NO DECISION · " + its tickers; the "unlisted"
    row is one grey line. Everything interpolated is escaped."""
    if item.get("source") == "unlisted":
        return ('<div style="font-family:Arial,Helvetica,sans-serif;border-left:4px solid #9ca3af;'
                'background:#1c1917;border-radius:0 6px 6px 0;padding:12px 16px;margin:0 0 10px 0;'
                f'color:#9ca3af;font-size:13px">{_html.escape(str(item.get("line") or ""))}</div>')
    _tl = item.get("tickers")
    tickers = [str(t) for t in _tl] if isinstance(_tl, (list, tuple)) else []
    call = {"kind": item.get("kind"), "badge": item.get("badge"), "tone": item.get("tone"),
            "line": item.get("line")}
    return _watchlist_non_buy_html(
        {"ticker": ", ".join(tickers), "score": item.get("score")}, call, None, None, slot_time,
        pointer=item.get("pointer"), extras=False)


def _watchlist_non_buy_html(e: dict, call: dict, wash_notes, new_tag, slot_time,
                            pointer: "str | None" = None, extras: bool = True) -> str:
    """The Watchlist card of a name that is not a sized buy (EmailUnsizedReadyOpenNow): a header that
    states the decision, the one decision line, the Grow Today pointer and an allowlist (R:R and its
    target note, "Not checked", the wash note, the chart-only deterioration caption). Everything
    else the buy card prints (the advisor summary, order line, risk, economics, capital basis, News
    checked, the deferral line, the deterioration warning) is a buy's and never prints here.
    D1 C5: `pointer` (None = the Grow Today pointer, as before) words the line under the decision; with
    `extras` False (a held row) the allowlist above is dropped too: no R:R, target note, "Not checked",
    wash note or chart caption."""
    ticker = _html.escape(str(e.get("ticker") or ""))
    score = e.get("score")
    accent = _NON_BUY_ACCENT.get(call["tone"], "#9ca3af")
    label = str(call["badge"]).upper()                       # "NO DECISION"
    if call["kind"] == watchlist_card_call.KIND_NOT_TODAY:
        # the badge is "Not a buy today"; the header dates it ("NOT A BUY AT 9:45 AM"): the call is
        # a snapshot of this run, and Home states the live one
        _clock = slot_time.strip() if isinstance(slot_time, str) else ""
        label = f"NOT A BUY AT {_html.escape(_clock)}" if _clock else "NOT A BUY TODAY"
    rr = e.get("rr") if extras else None
    rr_str = f"R:R {float(rr):.1f}:1" if rr is not None else ""
    _rr_note = e.get("rr_target_note") if extras else None
    rr_note = _rr_note if isinstance(_rr_note, str) and _rr_note else ""
    _unch = e.get("entry_unchecked") if extras else None
    unch_txt = "; ".join(
        str(u.get("why")) for u in ([] if _unch is None else _unch)
        if isinstance(u, dict) and u.get("why"))
    _chart = e.get("deterioration_chart_only") if extras else None
    chart = _chart if isinstance(_chart, str) and _chart.strip() else ""
    _pointer = morning_email._GROW_STATES_CALL if pointer is None else str(pointer)
    _new_tag_html = (
        '<span style="color:#38bdf8;font-weight:700">&nbsp;·&nbsp;'
        f'{_html.escape(str(new_tag))}</span>' if new_tag else '')
    return f"""
        <div style="border-left:4px solid {accent};background:#1c1917;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:0 0 10px 0;font-family:Arial,Helvetica,sans-serif">
          <div style="color:{accent};font-weight:700;font-size:13px;letter-spacing:.3px">
            {label} &nbsp;·&nbsp; <span style="color:#e5e7eb">{ticker}</span>
            {(f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;composite {composite_score_text(score)}/100</span>' if score is not None else '') + _new_tag_html}
          </div>
          <div style="color:#f1f5f9;font-size:13px;margin-top:6px">📐 {_html.escape(str(call["line"]))}</div>
          <div style="color:#9ca3af;font-size:12px;margin-top:4px">{_html.escape(_pointer)}</div>
          {f'<div style="color:#cbd5e1;font-size:12px;margin-top:5px">{rr_str}</div>' if rr_str else ''}
          {f'<div style="color:#9ca3af;font-size:11px;margin-top:2px">{_html.escape(rr_note)}</div>' if rr_note else ''}
          {f'<div style="color:#78716c;font-size:11px;margin-top:4px">Not checked: {_html.escape(unch_txt)}</div>' if unch_txt else ''}
          {_wash_note_html(wash_notes, e.get("ticker") if extras else None)}
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:4px">{_html.escape(chart)}</div>' if chart else ''}
        </div>"""


def _watchlist_card_html(e: dict, budget: "dict | None" = None,
                         wash_notes: "dict[str, str] | None" = None,
                         new_tag: "str | None" = None,
                         built_at: "str | None" = None,
                         slot_time: "str | None" = None) -> str:
    """One Watchlist card, as the one morning email (and, byte-for-byte,
    the standalone `render_watchlist_entries_email`) shows it. `e` is a card from
    `headless_alert_engine.compute_watchlist_entries`. `new_tag` (1c: "NEW SINCE 9:45 AM")
    renders after the composite, escaped. `render_watchlist_entries_email` still calls
    this but has no production caller since 1c (the cron now sends one email through
    `render_daily_action_email`); it is kept so a revert resumes the old email.
    The composite prints via `composite_score_text` (ScoreRound: a score one tenth under a
    band edge reads with a decimal, never rounded across the edge).
    PickZoneGuardEmailOnly follow-on (owner Q6, 2026-12-28): a sized card states ONE dated
    "→ Buy today (...): ~N shares between $lo and $hi (...) · stop $S" line from `pick_order`
    (the same helper as the top pick's card), built from the entry's own sizing; the card then
    prints no separate entry band, stop or size line.
    EmailUnsizedReadyOpenNow (owner 2026-12-29): the card is a buy ONLY when `watchlist_card_call.decide`
    finds an order line. Any other card is "NOT A BUY AT {slot_time}" (amber; "NOT A BUY TODAY" with no
    clock) or "NO DECISION" (grey), with ONE decision line (🏠 Home's own text for the same sizing), the
    pointer to 🏠 Grow Today and only R:R, "Not checked", the wash note and the chart-only caption: never
    the advisor summary ("open the position today"), the order, risk / economics, News checked or the
    deferral line (`_watchlist_non_buy_html`). `slot_time` is the run's ET clock ("9:45 AM",
    `budget_room.clock_et`); render-only, the decision itself reads no clock.
    `built_at` dates the line (`pick_order.day_of`); None leaves the date out."""
    _call = watchlist_card_call.decide(e, called=watchlist_card_call.is_called(budget))
    if _call["kind"] != watchlist_card_call.KIND_BUY:
        return _watchlist_non_buy_html(e, _call, wash_notes, new_tag, slot_time)
    ticker  = _html.escape(str(e.get("ticker") or ""))
    score   = e.get("score")
    rr      = e.get("rr")
    summary = _email_md_inline(str(e.get("summary") or ""))
    det_warning = e.get("deterioration_warning")
    _unch = e.get("entry_unchecked")
    unch_txt = "; ".join(
        str(u.get("why")) for u in ([] if _unch is None else _unch)
        if isinstance(u, dict) and u.get("why"))
    _pass = e.get("entry_passed")
    pass_txt = "; ".join(
        str(p.get("detail")) for p in ([] if _pass is None else _pass)
        if isinstance(p, dict) and p.get("check") == "news" and p.get("detail"))
    held_y  = e.get("held_yesterday")   # D5: "macro event" / "market risk-off"

    # (a) Two-tier header — a deterioration-flagged name previously got
    # the IDENTICAL green header as a clean one, with the warning buried
    # 3 lines down. entry_tier is the email's single source of truth here;
    # app.py tests the same `deterioration_warning` field directly.
    tier = entry_tier(det_warning)
    accent = "#f59e0b" if tier == "caution" else "#22c55e"
    header_label = (
        "⚠️ READY TO ENTER &nbsp;·&nbsp; WITH CAUTION" if tier == "caution"
        else "✅ READY TO ENTER"
    )

    # The buy's price is `pick_order`'s one line (both band bounds, the stop, the date), from the
    # entry's own sizing; the card-level `entry_lo` / `entry_hi` / `stop` are never printed as an
    # order, so no band or stop stands beside a no-size note. R:R keeps its own line.
    sz = e.get("sizing")
    if sz is None:
        sz = {}
    order_str = pick_order.order_text(
        pick_order.order_line(sz, mode=pick_order.MORNING),
        day=pick_order.day_of(built_at)) or ""
    zone_bits = []
    if rr is not None:
        zone_bits.append(f"R:R {float(rr):.1f}:1")
    zone_str = "  ·  ".join(zone_bits)
    # Where the Base target (so the R:R above) came from; own line under the zone.
    _rr_note = e.get("rr_target_note")
    rr_note = _rr_note if isinstance(_rr_note, str) and _rr_note else ""

    # (b) Economics line — honest, derived arithmetic, never a forecast.
    # Only the halves trade_economics.trade_economics could actually
    # derive are rendered (its own explicit-state contract): an
    # "unpriced"/"no_stop_room" entry renders neither bit rather than a
    # fabricated number. Phrased as a REQUIREMENT ("needs >N% win rate
    # to break even"), never "confidence"/"probability"/"odds" — a
    # reader must not be able to mistake this for a forecast.
    # Explicit `is None` check, not `... or {}` — `economics` is either
    # ABSENT (older card shape / a sizing failure upstream) or a real
    # dict; never explicitly written as a falsy sentinel, so collapsing
    # both onto `or {}` risks the offline-sentinel bug class this repo's
    # antipattern gate exists to catch (check_antipatterns.py).
    econ = e.get("economics")
    if econ is None:
        econ = {}
    econ_bits = []
    if econ.get("risk_per_share") is not None and econ.get("risk_pct") is not None:
        econ_bits.append(
            f"risk ${float(econ['risk_per_share']):.2f}/sh "
            f"(-{float(econ['risk_pct']):.1f}%)"
        )
    if econ.get("target") is not None and econ.get("gain_per_share") is not None:
        econ_bits.append(
            f"target ${float(econ['target']):.2f} "
            f"(+${float(econ['gain_per_share']):.2f}/sh)"
        )
    if econ.get("breakeven_pct") is not None:
        # ceil, not round: a true 32.4% rendered as ">32%" would understate
        # the bar this line exists to state honestly.
        econ_bits.append(
            f"needs >{math.ceil(float(econ['breakeven_pct']))}% win rate to break even"
        )
    econ_str = "  ·  ".join(econ_bits)

    # (c) Sizing block — F-272 parity with the interactive page. A
    # no-size marker renders its REASON, never a blank and never a
    # fabricated number (F-261 posture, non-negotiable); `_sizing_cap_note`
    # is reused as-is for every capped/infeasible disclosure rather than
    # re-implemented here.
    # Same explicit `is None` rationale as `econ` above (`sz` is read above, with the order line).
    sizing_html = ""
    # A size prints only through the order line: shares with no honest line (the sizing's price
    # outside its band, or no band) print no size, no risk and no cap note, the same as the top
    # pick's card and 🏠 Home's lane card (PickLineSilentDrop logs the missing reason).
    if sz.get("shares") and order_str:
        _sh = sz.get("shares")
        _risk_dollars = None
        try:
            if econ.get("risk_per_share") is not None:
                _risk_dollars = round(float(_sh) * float(econ["risk_per_share"]), 2)
        except (TypeError, ValueError):
            _risk_dollars = None
        # the order line above states the shares and the cost; only the risk stays, which the
        # capital-basis line below refers to ("That risk")
        if _risk_dollars is not None:
            sizing_html = (
                f'<div style="color:#f1f5f9;font-size:13px;margin-top:6px">'
                f'Risking ~${_risk_dollars:,.0f}</div>'
            )
        # Capital-basis re-expression (F-272 disclosure pattern) — awareness
        # only, no sizing/gate change. `basis` is authoritative per
        # capital_equivalent_risk's own contract, so a failed/absent
        # net-capital resolution (capital_basis == "unknown") correctly
        # renders NOTHING here rather than guessing "unlevered".
        if _risk_dollars is not None:
            _cer = capital_equivalent_risk(
                _risk_dollars, float(sz.get("portfolio_value") or 0.0),
                e.get("net_capital"), str(e.get("capital_basis") or "unknown"),
            )
            if _cer.get("state") == "levered":
                sizing_html += (
                    f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
                    f'⚖️ That risk is ~{float(_cer["capital_pct"]):.1f}% of your net capital '
                    f'(vs {float(_cer["gross_pct"]):.1f}% of gross book) — you&#39;re trading '
                    f'on margin, so it&#39;s a larger share of the capital you actually hold.</div>'
                )
            elif _cer.get("state") == "unknown":
                # Matches the interactive page's own caption. Staying silent
                # here would read as "unlevered" on the one surface where
                # that assumption is most expensive to get wrong.
                sizing_html += (
                    f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
                    f'⚖️ Capital-basis risk not shown — your account-cash figure is '
                    f'missing or too old to trust, so the margin-adjusted share of '
                    f'this risk could not be checked.</div>'
                )
        sizing_html += _sizing_cap_note(sz, budget, is_pick=False)
    elif sz.get("portfolio_unknown"):
        sizing_html = (
            f'<div style="color:#94a3b8;font-size:11px;margin-top:3px">'
            f'📐 Position sizing unavailable — your portfolio value could not be '
            f'verified for this run, so any share count would be a guess.</div>'
        )
    elif (sz.get("ceiling_infeasible") or sz.get("capital_infeasible")
          or sz.get("stop_infeasible") or sz.get("budget_exhausted")
          or sz.get("budget_unknown") or sz.get("room_infeasible")
          or sz.get("holding_unknown")):
        # budget_exhausted / budget_unknown carry NO `shares` (the daily
        # budget withheld the size) -- the note says why, never a blank.
        sizing_html = _sizing_cap_note(sz, budget, is_pick=False)

    _new_tag_html = (
        '<span style="color:#38bdf8;font-weight:700">&nbsp;·&nbsp;'
        f'{_html.escape(str(new_tag))}</span>' if new_tag else '')

    return f"""
        <div style="border-left:4px solid {accent};background:#1c1917;border-radius:0 6px 6px 0;
                    padding:12px 16px;margin:0 0 10px 0;font-family:Arial,Helvetica,sans-serif">
          <div style="color:{accent};font-weight:700;font-size:13px;letter-spacing:.3px">
            {header_label} &nbsp;·&nbsp; <span style="color:#e5e7eb">{ticker}</span>
            {(f'<span style="color:#9ca3af;font-weight:400">&nbsp;·&nbsp;composite {composite_score_text(score)}/100</span>' if score is not None else '') + _new_tag_html}
          </div>
          {f'<div style="color:#f1f5f9;font-size:14px;font-weight:600;margin-top:5px">→ {_html.escape(order_str)}</div>' if order_str else ''}{f'<div style="color:#cbd5e1;font-size:12px;margin-top:5px">{zone_str}</div>' if zone_str else ''}
          {f'<div style="color:#9ca3af;font-size:11px;margin-top:2px">{_html.escape(rr_note)}</div>' if rr_note else ''}
          {f'<div style="color:#cbd5e1;font-size:12px;margin-top:4px">{econ_str}</div>' if econ_str else ''}
          {sizing_html}{_wash_note_html(wash_notes, e.get("ticker"))}
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:4px">{summary}</div>' if summary else ''}
          {f'<div style="color:#a8a29e;font-size:12px;margin-top:4px">{_html.escape(str(det_warning))}</div>' if det_warning else ''}
          {f'<div style="color:#78716c;font-size:11px;margin-top:4px">News checked: {_html.escape(pass_txt)}</div>' if pass_txt else ''}
          {f'<div style="color:#78716c;font-size:11px;margin-top:4px">Not checked: {_html.escape(unch_txt)}</div>' if unch_txt else ''}
          {f'<div style="color:#fcd34d;font-size:12px;margin-top:4px">(deferred yesterday — {_html.escape(str(held_y))})</div>' if held_y else ''}
        </div>"""


def render_watchlist_entries_email(
    entries: list[dict], built_at: str, gate_degraded: bool = False,
    budget: "dict | None" = None, entry_run: "dict | None" = None,
    fit_read: bool = True, beta_read: bool = True,
    unpriced_line: "str | None" = None,
    wash_notes: "dict[str, str] | None" = None,
) -> tuple[str, str]:
    """Return (subject, html_body) for the Watchlist "Ready to Enter" proactive
    email — the headless counterpart to opening 📋 Watchlist and seeing an
    ENTER_NOW card (D-A: a separate, dedicated email, not folded into the
    morning buy-list).

    `entries` are ENTER_NOW cards from
    headless_alert_engine.compute_watchlist_entries() — already filtered to
    NEWLY-transitioning, not-held, not-otherwise-announced names (D-B/D-C).
    Non-empty guaranteed by caller. `gate_degraded` (D-D): a portfolio-fit leg
    couldn't be computed headlessly this run — disclosed. (Since entry-fail-closed
    C2a the scan holds a name whose fit check couldn't run, or whose unread beta
    could have blocked it, so a name that reaches this email either passed those
    checks or couldn't have been blocked by the unread leg.)
    `fit_read` / `beta_read` (CronSectorClaim) say which leg: the
    concentration/sector leg is claimed as having run only when `fit_read`
    (the holdings frame was read); when it is False neither sector nor beta
    ran. Defaults of True keep a legacy `gate_degraded=True`-only caller on
    the beta-only box.
    `unpriced_line` (buy-check C5, chunk A) -- `sector_unpriced.email_line`: part of
    the book couldn't be priced this run. ONE amber box carries it: shown even when
    `fit_read` / `beta_read` are True, and appended to the degraded box's body (never a
    second box) when that box is also showing. None renders exactly as before.
    `wash_notes` (entry-holds A2-3): {TICKER: wash-sale note text}; one amber line under
    each card named in it. None / empty renders exactly as before.

    Mirrors render_buy_picks_email's structure/style: dark cards, subject
    convention, footer disclaimer. The card's own `summary` prose is advisor
    text and may carry markdown bold, so it's routed through
    `_email_md_inline` (escape-then-bold) — never raw-interpolated, per the
    **bold**-leaks-literally class (2026-08-28 audit finding).

    2026-09-22 parity pass — the email carried ticker/score/entry-zone/R:R/
    stop/prose only, with none of the sizing or dollar-risk detail the
    interactive page has shown since F-249/F-272. Each entry may now also
    carry (all optional, attached best-effort by
    headless_alert_engine.compute_watchlist_entries; absent, never a
    fabricated 0, on a sizing/economics failure):
      `sizing`         — daily_briefing._position_size_for_render's output.
      `net_capital` / `capital_basis` — margin.resolve_net_capital's pair,
                         threaded through so capital_equivalent_risk can be
                         called with the SAME basis the sizing was computed
                         under, never re-derived here.
      `economics`      — trade_economics.trade_economics's output: honest
                         dollars-at-risk / dollars-at-target / breakeven-
                         win-rate arithmetic. Deliberately NOT a forecast —
                         see trade_economics.py's own docstring for why this
                         project refuses a fabricated "confidence" number.
    A deterioration-flagged entry (entry_tier == "caution") gets a visibly
    different amber header instead of the identical green banner a clean
    entry gets — previously buried 3 lines down as a footnote."""
    n = len(entries)
    tickers = ", ".join(
        dict.fromkeys(str(e.get("ticker") or "") for e in entries if e.get("ticker"))
    )
    subject = (
        f"DRISHTA · Watchlist Ready to Enter — {tickers}" if n == 1 else
        f"DRISHTA · {n} watchlist names newly Ready to Enter — {tickers}"
    )

    degraded_html = _watchlist_degraded_html(gate_degraded, fit_read, beta_read, unpriced_line)

    cards = [_watchlist_card_html(e, budget, wash_notes) for e in entries]

    # Entry-check disclosure (shared-entry-check chunk 5): the tone this run
    # used and every check that could not run, each line escaped. (Chunk-2
    # follow-up 6, fixed in buy-check C4b: a one-bar index series no longer
    # makes up a 0.0% move -- the provider omits that row, so the S&P read
    # fails and the tone reads as unavailable, never as a flat day.)
    _entry_footer_html = "".join(
        f'<div style="margin-top:6px">{_html.escape(ln)}</div>'
        for ln in email_footer_lines(entry_run)
    )

    body = _dark_shell(f"""
      <div style="max-width:640px;margin:0 auto">
        <div style="font-family:Arial,Helvetica,sans-serif;color:#f9fafb;font-size:18px;font-weight:700;margin-bottom:4px">
          DRISHTA · Watchlist Ready to Enter
        </div>
        <div style="font-family:Arial,Helvetica,sans-serif;color:#9ca3af;font-size:12px;margin-bottom:16px">
          {n} watchlist name{'s' if n != 1 else ''} newly cleared ENTER NOW · {_html.escape(_fmt_built_at(built_at))} ET
        </div>
        {degraded_html}
        {_budget_banner(budget, "this morning's emails")}
        {''.join(cards)}
        {_budget_save_failed_footer(budget)}
        <div style="font-family:Arial,Helvetica,sans-serif;color:#6b7280;font-size:11px;margin-top:18px;
                    border-top:1px solid #292524;padding-top:10px">
          These watchlist names newly cleared the same ENTER NOW checks 📋 Watchlist applies
          interactively (score, entry zone, risk/reward, portfolio fit). You already hold none of
          them, and none is on today's high-conviction scan or under an active protective call
          today. Sent once per name, the day it first clears — it will not repeat while the call
          persists. Advisory only — verify price is still near this level before acting.
          Composite clears a bar; it does not rank which names outperform — measured on this
          engine's own past calls. The engine finds candidates; the selection is yours.
          {_entry_footer_html}
        </div>
      </div>
    """)
    return subject, body


def _money_block(pkg: dict) -> str:
    """The Weekly Debrief email's "Where the money went" table: EXACTLY the rows
    📄 Reports → Performance Review → Last week shows (`period_attribution.waterfall_rows`,
    built once in the debrief package), formatted with the same
    `period_attribution.usd_plain(value, plus=not total)` the page's `_m_usd` wraps --
    minus the privacy mask.  "" when there are no rows (engine offline / no period)."""
    from stock_analyzer import period_attribution as _pa
    rows = pkg.get("waterfall_rows") if isinstance(pkg, dict) else None
    if not isinstance(rows, list) or not rows:
        return ""
    measured = pkg.get("result_status") in ("ok", "partial")
    if measured:
        heading = "Where the money went"
        # The shaded rows (the held-at-prior-close subtotal and its borrowed/own
        # split) restate lines above them, so only the UNSHADED lines sum to the
        # net change -- "every line adds up" was false (review, 2026-10-20).
        caption = (f"{_html.escape(str(pkg.get('d0') or '?'))} close → "
                   f"{_html.escape(str(pkg.get('d1') or '?'))} close · "
                   "the unshaded lines add up to the net-equity change")
        if pkg.get("dates_agree") is False:
            # the tiles' return uses account_return's own dates (return_d0/d1);
            # say the block's window differs instead of showing two silently
            caption += (" · measured over the account records' own dates, which "
                        "differ from the return above")
    else:
        heading = "Where the money went — positions only"
        caption = ("The account's own change can't be measured this week, so deposits, "
                   "income and the total aren't shown.")
    out = [
        "<div style='margin:8px 0 26px'>"
        f"<div style='font-size:0.95em;font-weight:700;color:#111827;margin:0 0 2px'>{heading}</div>"
        f"<div style='font-size:0.75em;color:#6b7280;margin:0 0 8px'>{caption}</div>"
        "<table width='100%' style='border-collapse:collapse;font-size:0.85em;"
        "border:1px solid #e5e7eb;border-radius:8px;overflow:hidden'>"
    ]
    last = len(rows) - 1
    for i, r in enumerate(rows):
        total, indent, breakdown = bool(r.get("total")), bool(r.get("indent")), bool(r.get("breakdown"))
        muted = indent or breakdown
        text = _pa.usd_plain(r.get("value"), plus=not total)
        colour = ""
        if text.startswith("-"):
            colour = "color:#dc2626;"
        elif text.startswith("+"):
            colour = "color:#059669;"
        if muted:
            colour = ""   # the muted row carries its own grey
        border = "border-bottom:1px solid #f1f5f9;" if i < last else ""
        pad_l = "30px" if indent else "12px"
        pad_v = "8px" if total else "6px"
        ital = "font-style:italic;" if breakdown else ""
        label = ("↳ " if indent else "") + _html.escape(str(r.get("label") or ""))
        note = r.get("note")
        note_html = (f" <span style='color:#9ca3af'>({_html.escape(str(note))})</span>" if note else "")
        tr_style = ("background:#f8fafc;color:#6b7280;" if muted else "") + ("font-weight:700;" if total else "")
        out.append(
            f"<tr style='{tr_style}'>"
            f"<td style='padding:{pad_v} 12px {pad_v} {pad_l};{border}{ital}'>{label}{note_html}</td>"
            f"<td style='padding:{pad_v} 12px;{border}text-align:right;{colour}{ital}'>{_html.escape(text)}</td>"
            "</tr>"
        )
    out.append("</table>")
    names = pkg.get("unmeasured")
    if names:
        out.append(
            "<div style='font-size:0.72em;color:#6b7280;margin:6px 2px 0'>"
            "Not measured (P&amp;L not included above): "
            + ", ".join(_html.escape(str(t)) for t in names)
            + " — couldn't be priced or replayed on every day.</div>"
        )
    out.append("</div>")
    return "".join(out)


def render_debrief_email(debrief: dict, week_had_trades: bool = False, prior: dict | None = None,
                         period: dict | None = None,
                         scorecard_lines: list | None = None) -> str:
    """Render the weekly portfolio debrief as a professional HTML email (light-mode-first).

    week_had_trades: True when a BUY/SELL landed inside the joined week — the
    equity-value tiles then reflect position-size changes as well as price
    moves, not price performance alone (same class of caveat as the Summary
    page's Alpha vs SPY tile, added 2026-07-26).
    prior: last week's saved weekly_debriefs row (or None), for a week-over-week
    alpha trend annotation on the Alpha tile. The delta is computed here in code,
    not narrated by the LLM — arithmetic on two numbers has zero business being
    left to a text-generation model when Python can just do it exactly.
    period: the debrief package (metrics_version 2 only) -- supplies the d0/d1
    close dates, the leverage range and the unknown-result reason the tiles and
    footnote name.  Ignored for a legacy (v1) debrief.
    scorecard_lines: the account scorecard's plain lines (scorecard.email_lines),
    or None / [] for no block.  Rendered here, outside the AI package and prompt,
    as a bordered box between the KPI tiles and the AI-written sections; the
    first line is the bold title, every line is HTML-escaped.
    """

    week_ending  = debrief.get("week_ending", "—")
    from stock_analyzer.debrief_advisor import generated_et_date
    generated_at = generated_et_date(debrief.get("generated_at"))   # ET day, not the UTC slice
    perf  = debrief.get("performance_pct")
    spy   = debrief.get("spy_pct")
    alpha = debrief.get("alpha_pct")

    v2 = debrief.get("metrics_version") == 2
    alpha_subtitle = "percentage points" if v2 else "vs benchmark"
    # Week-over-week only between rows measured the same way -- a v2 week against
    # a legacy equity-positions week would compare two different quantities.
    if prior is not None and prior.get("metrics_version") == debrief.get("metrics_version"):
        prior_alpha = prior.get("alpha_pct")
        if (alpha is not None and prior_alpha is not None
                and not (isinstance(alpha, float) and alpha != alpha)
                and not (isinstance(prior_alpha, float) and prior_alpha != prior_alpha)):
            _delta = float(alpha) - float(prior_alpha)
            _arrow = "▲" if _delta >= 0 else "▼"
            alpha_subtitle = (("percentage points" if v2 else "vs benchmark")
                              + f" &nbsp;·&nbsp; {_arrow} {_delta:+.1f}pp vs last wk")

    def _pct_cell(label: str, v: float | None, bold: bool = False, subtitle: str = "",
                  unit: str = "%") -> str:
        if v is None or (isinstance(v, float) and v != v):   # NaN != NaN
            v = None
        if v is None:
            val_html = "<span style='color:#6b7280'>N/A</span>"
        else:
            colour   = "#16a34a" if v >= 0 else "#dc2626"
            weight   = "700" if bold else "600"
            val_html = f"<span style='color:{colour};font-weight:{weight}'>{v:+.1f}{unit}</span>"
        lw = "700" if bold else "400"
        sub_html = (f"<div style='font-size:0.68em;color:#9ca3af;margin-top:3px'>{subtitle}</div>"
                    if subtitle else "")
        return (
            f"<td style='padding:14px 20px;text-align:center;border-right:1px solid #e5e7eb'>"
            f"<div style='font-size:0.75em;color:#6b7280;text-transform:uppercase;"
            f"letter-spacing:0.05em;font-weight:600;margin-bottom:4px'>{label}</div>"
            f"<div style='font-size:1.4em;font-weight:{lw}'>{val_html}</div>"
            f"{sub_html}"
            f"</td>"
        )

    perf_block = ""
    if v2:
        pkg = period or {}
        money_block = _money_block(pkg)
        if perf is None or (isinstance(perf, float) and perf != perf):
            reason = pkg.get("result_reason") or "the account result couldn't be measured for this period."
            perf_block = (
                "<p style='font-size:0.8em;color:#b45309;background:#fffbeb;"
                "border:1px solid #fde68a;border-radius:6px;padding:8px 12px;"
                "margin:20px 0;text-align:center'>"
                f"Account result unknown — {_html.escape(str(reason))}</p>"
            )
        else:
            d0 = _html.escape(str(pkg.get("return_d0") or pkg.get("d0") or "?"))
            d1 = _html.escape(str(pkg.get("return_d1") or pkg.get("d1") or "?"))
            # Same figure and rule as Reports' leverage caveat: the larger of the two
            # endpoint leverages (account_return.max_leverage), shown only above 1x.
            lev_max = pkg.get("max_leverage")
            lev_sentence = ""
            if isinstance(lev_max, (int, float)) and lev_max == lev_max and lev_max > 1:
                lev_sentence = (f" At up to {lev_max:.1f}&times; leverage your account moves roughly "
                                f"{lev_max:.1f}&times; the holdings' own move; SPY is unlevered.")
            perf_block = (
                "<table width='100%' style='border-collapse:collapse;background:#f8fafc;"
                "border:1px solid #e5e7eb;border-radius:8px;margin:20px 0 4px;overflow:hidden'>"
                "<tr>"
                + _pct_cell("Account", perf, bold=True, subtitle=f"net equity · {d0}→{d1} close")
                + _pct_cell("S&P 500", spy, subtitle="same dates · SPY")
                + _pct_cell("vs SPY", alpha, bold=True, subtitle=alpha_subtitle,
                            unit="pp").replace("border-right:1px solid #e5e7eb", "border-right:none")
                + "</tr></table>"
                "<p style='font-size:0.72em;color:#9ca3af;margin:0 0 20px;text-align:center'>"
                "Your account's net-equity change, flow-adjusted — the same figure as "
                "📄 Reports → Performance Review → Last week."
                + lev_sentence +
                "</p>"
            )
        _excl_line = pkg.get("excluded_account_line")
        if _excl_line:
            # N1 C6: an account row was left out (its book didn't match the journal);
            # say so beside the figures it affects, never silently.
            perf_block += (
                "<p style='font-size:0.75em;color:#b45309;background:#fffbeb;"
                "border:1px solid #fde68a;border-radius:6px;padding:8px 12px;"
                f"margin:0 0 20px;text-align:center'>⚠️ {_html.escape(str(_excl_line))}</p>"
            )
        perf_block += money_block
    elif perf is not None:
        # The trades caveat renders BEFORE the KPI tiles (not after) — a reader
        # sees the eye-catching % numbers first regardless of layout order, so
        # the caveat needs to land ahead of them to actually frame the read,
        # not trail behind it as a footnote nobody scrolls back up for.
        if week_had_trades:
            perf_block += (
                "<p style='font-size:0.75em;color:#b45309;background:#fffbeb;"
                "border:1px solid #fde68a;border-radius:6px;padding:8px 12px;"
                "margin:0 0 4px;text-align:center'>"
                "⚠️ Trades occurred this week — the figures below reflect position-size "
                "changes as well as price moves, not price performance alone."
                "</p>"
            )
        perf_block += (
            "<table width='100%' style='border-collapse:collapse;background:#f8fafc;"
            "border:1px solid #e5e7eb;border-radius:8px;margin:20px 0 4px;overflow:hidden'>"
            "<tr>"
            + _pct_cell("Portfolio", perf, bold=True, subtitle="this week · equity positions")
            + _pct_cell("S&P 500", spy, subtitle="this week · SPY")
            + _pct_cell("Alpha (unadjusted)", alpha, bold=True, subtitle=alpha_subtitle).replace("border-right:1px solid #e5e7eb", "border-right:none")
            + "</tr></table>"
            "<p style='font-size:0.72em;color:#9ca3af;margin:0 0 20px;text-align:center'>"
            "Weekly change in equity position value (Mon&#8202;–&#8202;Fri). "
            "Includes new positions opened this week. "
            "Different from Account page&#8202;'s all-time money-weighted return."
            "</p>"
        )

    _section = lambda t, c: _email_section(t, c, DEBRIEF_SECTION_COLOURS)

    scorecard_block = ""
    _sc_lines = [str(ln) for ln in scorecard_lines] if scorecard_lines else []
    if _sc_lines:
        scorecard_block = (
            "<div style='border:1px solid #d1d5db;border-radius:6px;padding:10px 12px;"
            "background:#f9fafb;font-size:0.9em;line-height:1.5;margin:0 0 20px'>"
            f"<b>{_html.escape(_sc_lines[0])}</b>"
            + "".join(f"<br>{_html.escape(ln)}" for ln in _sc_lines[1:])
            + "</div>"
        )

    _sections_version = debrief.get("decision_sections_version")
    sections_html = (
        _section("What happened",       debrief.get("section_facts", ""))
        + _section("Decisions you made",  debrief.get("section_decisions", ""))
        # batch 1b C2a: the heading says which hand wrote sections 3 and 4 (the app's
        # standing sell decisions, or the AI's old wording)
        + _section(_ds.section_heading("patterns", _sections_version),
                   debrief.get("section_patterns", ""))
        + _section(_ds.section_heading("watch", _sections_version),
                   debrief.get("section_watchnext", ""))
    )

    return (
        "<!DOCTYPE html><html lang='en'>"
        "<head><meta charset='UTF-8'><meta name='viewport' content='width=device-width'></head>"
        "<body style='background:#f3f4f6;color:#111827;font-family:-apple-system,BlinkMacSystemFont,"
        "\"Segoe UI\",Roboto,sans-serif;margin:0;padding:32px 16px'>"

        # Outer card
        "<div style='max-width:600px;margin:0 auto;background:#ffffff;"
        "border-radius:12px;box-shadow:0 1px 8px rgba(0,0,0,0.08);overflow:hidden'>"

        # Header band
        "<div style='background:linear-gradient(135deg,#1e3a5f 0%,#1e40af 100%);"
        "padding:28px 28px 22px'>"
        "<div style='font-size:1.35em;font-weight:800;color:#ffffff;letter-spacing:-0.01em'>"
        "DRISHTA Weekly Debrief</div>"
        f"<div style='color:#93c5fd;font-size:0.82em;margin-top:4px'>"
        f"Week ending {week_ending} &nbsp;·&nbsp; Generated {generated_at}</div>"
        "</div>"

        # Body
        f"<div style='padding:24px 24px 20px'>"
        f"{perf_block}"
        f"{scorecard_block}"
        f"{sections_html}"
        "</div>"

        # Footer
        "<div style='background:#f9fafb;border-top:1px solid #e5e7eb;"
        "padding:12px 24px;font-size:0.75em;color:#9ca3af;text-align:center'>"
        "DRISHTA &nbsp;·&nbsp; AI-generated retrospective &nbsp;·&nbsp; Not financial advice"
        "</div>"

        "</div>"  # close card
        "</body></html>"
    )


def render_intelligence_email(report: dict) -> str:
    """Render the monthly Decision Review (AI) (F-4) as a professional HTML
    email (light-mode-first; same template family as render_debrief_email)."""
    period_start = str(report.get("period_start", "—"))[:10]
    period_end   = str(report.get("period_end", "—"))[:10]
    generated_at = str(report.get("generated_at", ""))[:10]
    engine_alpha = report.get("engine_alpha_pct")
    acted        = report.get("acted_count")
    missed       = report.get("missed_count")

    # Headline metric strip — engine alpha (Q0) + acted/missed (Q1)
    def _alpha_html(v) -> str:
        if v is None or (isinstance(v, float) and v != v):   # NaN != NaN
            v = None
        if v is None:
            return "<span style='color:#6b7280'>N/A</span>"
        colour = "#16a34a" if v >= 0 else "#dc2626"
        return f"<span style='color:{colour};font-weight:700'>{v:+.1f} pp</span>"

    def _metric_cell(label: str, inner: str, last: bool = False) -> str:
        border = "" if last else "border-right:1px solid #e5e7eb"
        return (
            f"<td style='padding:14px 20px;text-align:center;{border}'>"
            f"<div style='font-size:0.72em;color:#6b7280;text-transform:uppercase;"
            f"letter-spacing:0.05em;font-weight:600;margin-bottom:4px'>{label}</div>"
            f"<div style='font-size:1.3em;font-weight:700'>{inner}</div></td>"
        )

    # Skipped-names average: frozen in the report's viz snapshot; reports saved before it
    # was added lack the key and read "—" (never recomputed, never 0).
    _viz = report.get("viz_json")
    _skipped_html = (
        _alpha_html(_viz.get("avg_skipped_names_alpha"))
        if isinstance(_viz, dict) and "avg_skipped_names_alpha" in _viz else "—"
    )

    perf_block = (
        "<table width='100%' style='border-collapse:collapse;background:#f8fafc;"
        "border:1px solid #e5e7eb;border-radius:8px;margin:20px 0;overflow:hidden'><tr>"
        + _metric_cell("Bought: avg vs SPY", _alpha_html(engine_alpha))
        + _metric_cell("Skipped: avg vs SPY", _skipped_html)
        + _metric_cell("Names you bought", f"{acted if acted is not None else '—'}")
        + _metric_cell("Names you skipped", f"{missed if missed is not None else '—'}", last=True)
        + "</tr></table>"
    )

    # The one-paragraph "what acted means" footnote, from the viz frozen with the
    # report (None for a report saved under the older acted rule). The still-open /
    # not-judged bullets arrive inside the Signal discipline text.
    from stock_analyzer.monthly_entry_calls import rule_note as _rule_note
    from stock_analyzer.util import safe_html as _sh
    _note = _rule_note(_viz)
    if _note is not None:
        perf_block += (
            f"<div style='margin:-8px 0 16px;font-size:0.78em;line-height:1.5;"
            f"color:#6b7280'>{_sh(_note)}</div>"
        )

    _SECTION_COLOURS = {
        "Entry quality":     "#3b82f6",   # blue — the engine's half
        "Signal discipline": "#8b5cf6",   # purple — the user's half
        "Pattern & focus":   "#f59e0b",   # amber
    }

    _section = lambda t, c: _email_section(t, c, _SECTION_COLOURS)

    sections_html = (
        _section("Entry quality",     report.get("section_entry_quality", ""))
        + _section("Signal discipline", report.get("section_signal_discipline", ""))
        + _section("Pattern & focus",   report.get("section_patterns", ""))
    )

    return (
        "<!DOCTYPE html><html lang='en'>"
        "<head><meta charset='UTF-8'><meta name='viewport' content='width=device-width'></head>"
        "<body style='background:#f3f4f6;color:#111827;font-family:-apple-system,BlinkMacSystemFont,"
        "\"Segoe UI\",Roboto,sans-serif;margin:0;padding:32px 16px'>"
        "<div style='max-width:600px;margin:0 auto;background:#ffffff;"
        "border-radius:12px;box-shadow:0 1px 8px rgba(0,0,0,0.08);overflow:hidden'>"
        # Header band
        "<div style='background:linear-gradient(135deg,#1e3a5f 0%,#1e40af 100%);padding:28px 28px 22px'>"
        "<div style='font-size:1.35em;font-weight:800;color:#ffffff;letter-spacing:-0.01em'>"
        "DRISHTA Monthly Decision Review</div>"
        f"<div style='color:#93c5fd;font-size:0.82em;margin-top:4px'>"
        f"{period_start} → {period_end} &nbsp;·&nbsp; Generated {generated_at}</div></div>"
        # Body
        f"<div style='padding:24px 24px 20px'>{perf_block}{sections_html}</div>"
        # Footer
        "<div style='background:#f9fafb;border-top:1px solid #e5e7eb;padding:12px 24px;"
        "font-size:0.75em;color:#9ca3af;text-align:center'>"
        "DRISHTA &nbsp;·&nbsp; AI-generated retrospective &nbsp;·&nbsp; "
        "Surfaces patterns; never changes a gate &nbsp;·&nbsp; Not financial advice</div>"
        "</div></body></html>"
    )


def send_email_resend(*, api_key: str, sender: str, to: str, subject: str, html: str,
                      timeout: int = 20) -> tuple[bool, str]:
    """POST one email via Resend. Returns (ok, detail). `detail` carries the HTTP
    status + truncated Resend error body on failure (NOT echoing the recipient or
    key — safe to log), or "" on success. Never raises.

    `sender` must be a verified Resend sender (e.g. 'DRISHTA <alerts@yourdomain>'
    or the onboarding 'onboarding@resend.dev'). `to` is a single address. NB:
    Resend's onboarding sender is sandboxed — it can ONLY deliver to the account
    owner's own email until a custom domain is verified."""
    if not api_key:
        return False, "no api_key"
    if not sender:
        return False, "no sender (ALERT_EMAIL_FROM)"
    if not to:
        return False, "no recipient (ALERT_EMAIL_TO)"
    try:
        resp = requests.post(
            _RESEND_ENDPOINT,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"from": sender, "to": [to], "subject": subject, "html": html},
            timeout=timeout,
        )
        if 200 <= resp.status_code < 300:
            return True, ""
        return False, f"HTTP {resp.status_code}: {(resp.text or '')[:300]}"
    except Exception as e:
        return False, f"exception: {type(e).__name__}: {e}"


def render_liveness_email(
    sweep: "dict | None",
    shelf_down: "list[dict]",
    shelf_warn: "list[dict]",
    built_at: str,
) -> "tuple[str, str]":
    """Email (subject, html) for the weekly ticker-liveness and shelf-life check.

    Called from the Saturday maintenance cron lane when: a dead ticker was
    confirmed, a name was kept with no dead call (`sweep["unconfirmed"]`: a
    price with no date, or the check couldn't run), the batch was
    inconclusive, the sweep raised (None), or a reference table has expired
    (severity == "down").

    Chore/awareness only — never gates a recommendation, never suppresses a pick.

    STYLING: dark-on-light (same as render_db_outage_email) because email clients
    strip <body> styling, leaving near-white text invisible on a white background —
    verified live on 2026-08-16.  Do NOT align this to the other dark-body renderers
    without re-testing in a real inbox.

    Pure string building: no DB, no Streamlit, no network.
    """
    from stock_analyzer.util import safe_html as _sh
    from stock_analyzer.constants import (
        ROSTER_STALE_MAX_SESSIONS,
        TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT,
    )

    _dead_list = sweep.get("dead") if sweep is not None else None
    n_dead = len(_dead_list) if _dead_list is not None else 0
    _unc_list = sweep.get("unconfirmed") if sweep is not None else None
    n_unc = len(_unc_list) if _unc_list is not None else 0
    n_shelf_down = len(shelf_down)
    # Every unconfirmed name is a "couldn't check" (the layer failed, nothing
    # was read): the subject says "no verdict", not "kept, no dead call".
    _unc_all_unchecked = bool(_unc_list) and all(
        isinstance(u, dict) and u.get("reason") == "couldn't check"
        for u in _unc_list
    )

    # ── Subject ───────────────────────────────────────────────────────────────
    if sweep is None:
        subject = "DRISHTA · Maintenance: roster-liveness check failed — no verdict this week"
    elif sweep.get("status") == "inconclusive":
        subject = "DRISHTA · Maintenance: roster-liveness inconclusive — provider may be degraded"
    elif n_dead and n_shelf_down:
        subject = (
            f"DRISHTA · Maintenance: {n_dead} dead ticker{'s' if n_dead != 1 else ''}"
            f" + {n_shelf_down} expired table{'s' if n_shelf_down != 1 else ''}"
            f" — curation needed"
        )
    elif n_dead:
        subject = (
            f"DRISHTA · Maintenance: {n_dead} dead ticker{'s' if n_dead != 1 else ''}"
            f" found in rosters — curation needed"
        )
    elif n_unc and n_shelf_down:
        if _unc_all_unchecked:
            subject = (
                f"DRISHTA · Maintenance: roster liveness: no verdict this week"
                f" (the check couldn't run for {n_unc} name{'s' if n_unc != 1 else ''})"
                f" + {n_shelf_down} expired table{'s' if n_shelf_down != 1 else ''}"
            )
        else:
            subject = (
                f"DRISHTA · Maintenance: {n_unc} roster name{'s' if n_unc != 1 else ''}"
                f" kept, no dead call this week + {n_shelf_down} expired"
                f" table{'s' if n_shelf_down != 1 else ''}"
            )
    elif n_unc:
        if _unc_all_unchecked:
            subject = (
                f"DRISHTA · Maintenance: roster liveness: no verdict this week"
                f" (the check couldn't run for {n_unc} name{'s' if n_unc != 1 else ''})"
            )
        else:
            subject = (
                f"DRISHTA · Maintenance: {n_unc} roster name{'s' if n_unc != 1 else ''}"
                f" kept, no dead call this week"
            )
    elif n_shelf_down:
        subject = (
            f"DRISHTA · Maintenance: {n_shelf_down} reference"
            f" table{'s' if n_shelf_down != 1 else ''} expired — extend now"
        )
    else:
        # Unreachable via cron_runner, which only calls this when there IS a
        # finding. Guarded anyway so a future caller can't ship the nonsense
        # subject "0 reference tables expired".
        subject = "DRISHTA · Maintenance: roster-liveness report"

    # ── Sweep section ─────────────────────────────────────────────────────────
    if sweep is None:
        sweep_html = """
        <div style="border-left:3px solid #dc2626;background:#fef2f2;border-radius:0 4px 4px 0;
                    padding:10px 14px;margin:0 0 14px 0">
          <div style="color:#991b1b;font-weight:700;font-size:13px">
            Ticker-liveness batch check could not run
          </div>
          <div style="color:#7f1d1d;font-size:12px;margin-top:4px">
            The batch download raised an exception before producing any result.
            There is no verdict this week — the rosters may or may not contain
            stale tickers.  Check the Railway maintenance cron-service logs for
            the traceback.  Silence would have been indistinguishable from a
            clean run.
          </div>
        </div>"""
    elif sweep.get("status") == "inconclusive":
        hp = sweep.get("health_pct", 0.0)
        suspects_n = sweep.get("suspects_n", 0)
        roster_n = sweep.get("roster_n", 0)
        sweep_html = f"""
        <div style="border-left:3px solid #d97706;background:#fffbeb;border-radius:0 4px 4px 0;
                    padding:10px 14px;margin:0 0 14px 0">
          <div style="color:#92400e;font-weight:700;font-size:13px">
            Ticker-liveness sweep inconclusive
          </div>
          <div style="color:#78350f;font-size:12px;margin-top:4px">
            Batch health {_sh(f'{hp:.1f}%')} — only
            {_sh(str(roster_n - suspects_n))} of {_sh(str(roster_n))} roster
            tickers returned price data ({_sh(str(suspects_n))} suspect).
            This is below the {_sh(f'{TICKER_LIVENESS_MIN_BATCH_HEALTH_PCT:.0f}%')}
            threshold required to trust the verdict.  The data provider was likely
            rate-limited or temporarily degraded.  No dead-ticker conclusion is
            drawn; the check will re-run next Saturday.  Silence would have been
            indistinguishable from a clean run — this email states there is no verdict.
          </div>
        </div>"""
    else:
        sweep_html = ""
        if n_dead:
            rows = ""
            for d in sweep["dead"]:
                tk = _sh(str(d.get("ticker") or ""))
                _rosters = d.get("rosters")
                rosters = _sh(", ".join(sorted(_rosters if _rosters is not None else [])))
                _lpd = d.get("last_price_date")
                why = (f"last price {_sh(str(_lpd))}" if _lpd
                       else "no price from any source")
                rows += f"""
            <div style="border-bottom:1px solid #fecaca;padding:6px 0">
              <span style="font-family:monospace;color:#b91c1c;font-weight:700">{tk}</span>
              <span style="color:#3f3f46;font-size:12px;margin-left:8px">
                {why} · appears in: {rosters}
              </span>
            </div>"""
            sweep_html += f"""
        <div style="margin:0 0 14px 0">
          <div style="color:#b91c1c;font-weight:700;font-size:13px;margin-bottom:6px">
            {n_dead} dead ticker{'s' if n_dead != 1 else ''} confirmed
          </div>
          <div style="background:#fef2f2;border:1px solid #fecaca;
                      border-radius:4px;padding:10px 14px">
            {rows}
          </div>
          <div style="color:#52525b;font-size:12px;margin-top:8px">
            Dead means no provider (Finnhub, yfinance) returned a price, or the
            last price is more than {_sh(str(ROSTER_STALE_MAX_SESSIONS))} trading
            sessions old.  Remove each from the roster(s) listed above and update
            the shelf-registry date in reference_shelf.py.
          </div>
        </div>"""
        if n_unc:
            rows = ""
            for u in sweep["unconfirmed"]:
                tk = _sh(str(u.get("ticker") or ""))
                reason = _sh(str(u.get("reason") or "couldn't check"))
                rows += f"""
            <div style="border-bottom:1px solid #fde68a;padding:6px 0">
              <span style="color:#78350f;font-size:12px">
                Kept in the roster, no dead call:
                <span style="font-family:monospace;font-weight:700">{tk}</span>
                ({reason})
              </span>
            </div>"""
            sweep_html += f"""
        <div style="margin:0 0 14px 0">
          <div style="background:#fffbeb;border:1px solid #fde68a;
                      border-radius:4px;padding:10px 14px">
            {rows}
          </div>
          <div style="color:#52525b;font-size:12px;margin-top:8px">
            These names stay in the roster this week; the check re-runs next
            Saturday.
          </div>
        </div>"""
        if not n_dead and not n_unc:
            hp = sweep.get("health_pct", 0.0)
            roster_n = sweep.get("roster_n", 0)
            sweep_html = f"""
        <div style="border-left:3px solid #16a34a;background:#f0fdf4;
                    border-radius:0 4px 4px 0;padding:10px 14px;margin:0 0 14px 0">
          <div style="color:#15803d;font-weight:700;font-size:13px">
            All {_sh(str(roster_n))} roster tickers alive
            (batch health {_sh(f'{hp:.1f}%')})
          </div>
        </div>"""

    # ── Shelf-down section ────────────────────────────────────────────────────
    shelf_down_html = ""
    if shelf_down:
        rows = ""
        for r in shelf_down:
            label = _sh(str(r.get("label") or r.get("key") or ""))
            detail = _sh(str(r.get("detail") or ""))
            loc = _sh(str(r.get("location") or ""))
            consequence = _sh(str(r.get("consequence") or ""))
            rows += f"""
            <div style="border-bottom:1px solid #fecaca;padding:8px 0">
              <div style="color:#991b1b;font-weight:700;font-size:13px">{label}</div>
              <div style="color:#7f1d1d;font-size:12px;margin-top:2px">{detail}</div>
              <div style="color:#52525b;font-size:12px;margin-top:2px">
                Location: <code>{loc}</code>
              </div>
              <div style="color:#3f3f46;font-size:12px;margin-top:2px">
                Impact: {consequence}
              </div>
            </div>"""
        shelf_down_html = f"""
        <div style="margin:0 0 14px 0">
          <div style="color:#b91c1c;font-weight:700;font-size:13px;margin-bottom:6px">
            {n_shelf_down} expired reference table{'s' if n_shelf_down != 1 else ''}
          </div>
          <div style="background:#fef2f2;border:1px solid #fecaca;
                      border-radius:4px;padding:10px 14px">
            {rows}
          </div>
        </div>"""

    # ── Shelf-warn section (secondary: included only when already emailing) ───
    shelf_warn_html = ""
    if shelf_warn:
        rows = ""
        for r in shelf_warn:
            sev = _sh(str(r.get("severity") or ""))
            label = _sh(str(r.get("label") or r.get("key") or ""))
            detail = _sh(str(r.get("detail") or ""))
            color = "#d97706" if r.get("severity") == "warn" else "#6b7280"
            rows += f"""
            <div style="border-bottom:1px solid #e4e4e7;padding:6px 0">
              <span style="color:{color};font-size:12px;font-weight:600">
                {sev.upper()}
              </span>
              <span style="color:#3f3f46;font-size:12px;margin-left:6px">
                {label}: {detail}
              </span>
            </div>"""
        shelf_warn_html = f"""
        <div style="margin:0 0 14px 0;color:#3f3f46;font-size:12px">
          <div style="font-weight:600;margin-bottom:6px">
            Reference tables approaching expiry
          </div>
          <div style="background:#fafaf9;border:1px solid #e4e4e7;
                      border-radius:4px;padding:10px 14px">
            {rows}
          </div>
        </div>"""

    body = f"""<!DOCTYPE html><html><body style="margin:0;padding:20px;background:#f4f4f5">
      <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #d4d4d8;
                  border-radius:8px;padding:22px;font-family:Arial,Helvetica,sans-serif">
        <div style="color:#18181b;font-size:18px;font-weight:700">
          DRISHTA · Weekly Roster-Liveness Check
        </div>
        <div style="color:#52525b;font-size:12px;margin-top:4px;margin-bottom:16px">
          Chore report · built {_sh(_fmt_built_at(built_at))} ET ·
          awareness only, never gates a recommendation
        </div>
        {sweep_html}
        {shelf_down_html}
        {shelf_warn_html}
        <div style="color:#71717a;font-size:11px;margin-top:16px;
                    border-top:1px solid #e4e4e7;padding-top:10px">
          Saturday maintenance lane · runs weekly.  You are receiving this
          because the liveness check found something (or could not produce a
          verdict) — silence is indistinguishable from health.
        </div>
      </div>
    </body></html>"""
    return subject, body


def render_data_quality_email(findings: "list[dict]", built_at: str) -> "tuple[str, str]":
    """Email (subject, html) for the weekly data-maintenance / data-quality
    sweep (docs/plans/data-maintenance-framework.md Phase 1;
    `stock_analyzer.data_maintenance.run_all_checks`).

    Called from the Saturday maintenance cron lane ONLY when at least one
    finding row is warn/down/unknown — never on an all-"ok" run, mirroring
    `render_liveness_email`'s posture exactly (a chore email, not a nag on
    every clean run).

    Chore/awareness only — never gates a recommendation, never suppresses a
    pick, never deletes/changes a row (Phase 1 is detection-only, no
    remediation path exists yet).

    STYLING: dark-on-light (same as render_liveness_email / render_db_
    outage_email) — see render_liveness_email's own docstring for why
    (email clients strip <body> styling, leaving near-white text invisible
    on a white background). Do NOT align this to a different convention
    without re-testing in a real inbox.

    Pure string building: no DB, no Streamlit, no network.
    """
    from stock_analyzer.util import safe_html as _sh

    warn = [f for f in (findings or []) if f.get("severity") == "warn"]
    unknown = [f for f in (findings or []) if f.get("severity") in ("unknown", "down")]
    n_warn, n_unknown = len(warn), len(unknown)

    # ── Subject ───────────────────────────────────────────────────────────────
    if n_warn and n_unknown:
        subject = (
            f"DRISHTA · Maintenance: {n_warn} data-quality finding{'s' if n_warn != 1 else ''}"
            f" + {n_unknown} check{'s' if n_unknown != 1 else ''} could not run"
        )
    elif n_warn:
        subject = (
            f"DRISHTA · Maintenance: {n_warn} data-quality finding{'s' if n_warn != 1 else ''}"
            " — see the findings below"
        )
    elif n_unknown:
        subject = (
            f"DRISHTA · Maintenance: {n_unknown} data-quality check"
            f"{'s' if n_unknown != 1 else ''} could not run"
        )
    else:
        # Unreachable via cron_runner, which only calls this when there IS a
        # finding — guarded anyway so a future caller can't ship a nonsense
        # "0 findings" subject.
        subject = "DRISHTA · Maintenance: data-quality report"

    def _rows_html(items: "list[dict]", border: str, text_color: str, sub_color: str) -> str:
        rows = ""
        for f in items:
            label = _sh(str(f.get("label") or f.get("key") or ""))
            detail = _sh(str(f.get("detail") or ""))
            rows += f"""
            <div style="border-bottom:1px solid {border};padding:8px 0">
              <div style="color:{text_color};font-weight:700;font-size:13px">{label}</div>
              <div style="color:{sub_color};font-size:12px;margin-top:2px">{detail}</div>
            </div>"""
        return rows

    warn_html = ""
    if warn:
        rows = _rows_html(warn, "#fecaca", "#991b1b", "#7f1d1d")
        warn_html = f"""
        <div style="margin:0 0 14px 0">
          <div style="color:#b91c1c;font-weight:700;font-size:13px;margin-bottom:6px">
            {n_warn} finding{'s' if n_warn != 1 else ''} to review
          </div>
          <div style="background:#fef2f2;border:1px solid #fecaca;
                      border-radius:4px;padding:10px 14px">
            {rows}
          </div>
          <div style="color:#52525b;font-size:12px;margin-top:8px">
            Report-only — nothing was deleted or changed. Review at your own
            pace on 🩺 System Trust → ⑦ Data quality.
          </div>
        </div>"""

    unknown_html = ""
    if unknown:
        rows = _rows_html(unknown, "#e4e4e7", "#3f3f46", "#52525b")
        unknown_html = f"""
        <div style="margin:0 0 14px 0">
          <div style="color:#71717a;font-weight:700;font-size:13px;margin-bottom:6px">
            {n_unknown} check{'s' if n_unknown != 1 else ''} could not run
          </div>
          <div style="background:#fafaf9;border:1px solid #e4e4e7;
                      border-radius:4px;padding:10px 14px">
            {rows}
          </div>
        </div>"""

    body = f"""<!DOCTYPE html><html><body style="margin:0;padding:20px;background:#f4f4f5">
      <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #d4d4d8;
                  border-radius:8px;padding:22px;font-family:Arial,Helvetica,sans-serif">
        <div style="color:#18181b;font-size:18px;font-weight:700">
          DRISHTA · Weekly Data-Quality Check
        </div>
        <div style="color:#52525b;font-size:12px;margin-top:4px;margin-bottom:16px">
          Chore report · built {_sh(_fmt_built_at(built_at))} ET ·
          detection only, never gates a recommendation
        </div>
        {warn_html}
        {unknown_html}
        <div style="color:#71717a;font-size:11px;margin-top:16px;
                    border-top:1px solid #e4e4e7;padding-top:10px">
          Saturday maintenance lane · runs weekly. You are receiving this
          because at least one check found something (or could not run) —
          silence is indistinguishable from health. Nothing here deletes or
          changes a row — Phase 1 is detection-only.
        </div>
      </div>
    </body></html>"""
    return subject, body


def render_llm_monitor_email(items: "list[dict]", built_at: str) -> "tuple[str, str]":
    """Email (subject, html) for the monthly decision-role check
    (`stock_analyzer.llm_eval_monitor.email_items`; LLM-1 Part B item 1, F-352).

    Called from the Saturday maintenance lane ONLY when at least one role has a finding;
    a clean or could-not-run month is silent (System Trust shows it). One block per finding
    role (role, model, effort, summary, the finding lines), then one line per other role
    checked in the same run. Nothing was switched: models change only in App Settings.

    STYLING: dark-on-light, same as render_data_quality_email. Every interpolation goes
    through `util.safe_html`. Pure string building: no DB, no Streamlit, no network.
    """
    from stock_analyzer.util import safe_html as _sh

    rows = [i for i in (items or []) if isinstance(i, dict)]
    found = [i for i in rows if i.get("verdict") == "finding"]
    others = [i for i in rows if i.get("verdict") != "finding"]
    n = len(found)
    subject = (f"DRISHTA · Monthly AI check: {n} finding{'s' if n != 1 else ''} "
               f"({', '.join(str(i.get('role')) for i in found)})")

    def _ident(i: dict) -> str:
        model, effort = i.get("model"), i.get("effort")
        return f"{model}, effort {effort}" if effort else f"{model}"

    found_html = ""
    for i in found:
        _fl = i.get("findings")
        lines = "".join(
            f'<div style="color:#7f1d1d;font-size:12px;margin-top:4px">{_sh(str(f))}</div>'
            for f in (_fl if isinstance(_fl, (list, tuple)) else ()))
        if i.get("saved") is False:
            lines += ('<div style="color:#7f1d1d;font-size:12px;margin-top:6px;font-weight:700">'
                      "This result could not be saved, so System Trust won't show it; see the "
                      "cron-maintenance log.</div>")
        found_html += f"""
        <div style="background:#fef2f2;border:1px solid #fecaca;border-radius:4px;
                    padding:10px 14px;margin:0 0 12px 0">
          <div style="color:#991b1b;font-weight:700;font-size:13px">
            {_sh(str(i.get("role")))} ({_sh(_ident(i))})
          </div>
          <div style="color:#52525b;font-size:12px;margin-top:2px">{_sh(str(i.get("summary")))}</div>
          {lines}
        </div>"""

    other_html = ""
    for i in others:
        if i.get("verdict") == "couldnt_run":
            text = f"couldn't run: {i.get('reason')}"
        elif i.get("verdict") == "clean":
            text = "clean (no change found)"
        else:
            text = f"{i.get('verdict')}"
        other_html += (f'<div style="color:#52525b;font-size:12px;margin-top:4px">'
                       f'{_sh(str(i.get("role")))}: {_sh(text)}</div>')
    if other_html:
        other_html = f'<div style="margin:0 0 14px 0">{other_html}</div>'

    body = f"""<!DOCTYPE html><html><body style="margin:0;padding:20px;background:#f4f4f5">
      <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #d4d4d8;
                  border-radius:8px;padding:22px;font-family:Arial,Helvetica,sans-serif">
        <div style="color:#18181b;font-size:18px;font-weight:700">
          DRISHTA · Monthly decision-role check
        </div>
        <div style="color:#52525b;font-size:12px;margin-top:4px;margin-bottom:16px">
          Chore report · built {_sh(_fmt_built_at(built_at))} ET ·
          measurement only, never gates a recommendation
        </div>
        {found_html}
        {other_html}
        <div style="color:#71717a;font-size:11px;margin-top:16px;
                    border-top:1px solid #e4e4e7;padding-top:10px">
          Nothing was switched. Models change only in ⚙️ App Settings, after a passing eval.
          Details: 🩺 System Trust → 🤖 AI models → Monthly decision-role check.
        </div>
      </div>
    </body></html>"""
    return subject, body

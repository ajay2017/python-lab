"""Same-day macro release timing: has today's release already happened?

Pre-release advice ("reduce before the release", "hold through the print",
"be at your terminal") is wrong once a same-day release time has passed. The
Brief is memoized per composition, so the build cannot check the clock; these
pure helpers let the RENDER layer swap the wording instead.

Pure: no I/O, no clock reads. ``now`` is passed in (an aware or naive ET
datetime from ``market_time.now_et()``); an aware ``now`` is converted to ET.
"""
from __future__ import annotations

from stock_analyzer.constants import NYSE_REGULAR_OPEN_ET
from stock_analyzer.market_time import ET

_TRIGGER_AFTER_RELEASE = ("Released: the pre-event call has ended. The app makes no macro trade "
                          "on affected names after the release.")
# entry_eligibility.macro_block_map never lifts a same-day Fed Policy hold, so
# only that category may say new entries stay held.
_FED_HELD_TAIL = " New entries in affected names stay held today."
_FED_CATEGORY = "Fed Policy"


def _parse_hhmm(time_et):
    """Return (hour, minute) for a valid "HH:MM" string, else None."""
    if not isinstance(time_et, str):
        return None
    parts = time_et.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hh, mm = int(parts[0]), int(parts[1])
    except (TypeError, ValueError):
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh, mm


def release_passed(ev_date, time_et, now):
    """Has the release happened? False for a future day; True for a past day
    (e.g. a memoized Brief carried past midnight); on the event day None when
    the time is unknown, else whether ``now`` is at or past the release time.
    An aware ``now`` is converted to ET first."""
    try:
        if getattr(now, "tzinfo", None) is not None:
            now = now.astimezone(ET)
        today = now.date()
        if ev_date > today:
            return False
        if ev_date < today:
            return True
    except Exception:
        return False
    hm = _parse_hhmm(time_et)
    if hm is None:
        return None
    return (now.hour, now.minute) >= hm


def premarket_window_passed(ev_date, time_et, now) -> bool:
    """Has the pre-market window the post-release rules mean ("Check {ticker} pre-market")
    already closed? That window ends at the regular open (`NYSE_REGULAR_OPEN_ET`, 09:30 ET)
    of the first session the release can move: the release day itself for a release before
    the open (CPI / NFP / GDP at 08:30), the NEXT session for one at or after it (FOMC at
    14:00), and the release day when its time is unknown (the earlier window, so the text
    says "now" rather than naming a window that may be gone). A weekend or holiday ``ev_date``
    reads as the next session. ``now`` is passed in (an aware ``now`` is converted to ET); an
    unreadable input is False (the rule keeps its pre-market wording), like ``release_passed``."""
    try:
        from stock_analyzer.fill_session import next_session, session_on_or_after
        if getattr(now, "tzinfo", None) is not None:
            now = now.astimezone(ET)
        oh, om = NYSE_REGULAR_OPEN_ET
        day = session_on_or_after(ev_date)
        hm = _parse_hhmm(time_et)
        if hm is not None and hm >= (oh, om):
            day = next_session(day)
        return (now.date(), now.hour, now.minute) >= (day, oh, om)
    except Exception:
        return False


def released_text(time_et) -> str:
    hm = _parse_hhmm(time_et)
    at = f" at {hm[0]:02d}:{hm[1]:02d} ET" if hm else ""
    return f"Released{at} — see 📅 Economic Calendar → 📊 Post-Event Results."


def refresh_macro_card(item, now):
    """Return a copy of a Brief macro card with post-release wording when its
    release has passed; otherwise ``item`` unchanged. Never raises."""
    try:
        if not isinstance(item, dict) or item.get("kind") != "macro":
            return item
        t = item.get("_event_time_et")
        if release_passed(item.get("_event_date"), t, now) is not True:
            return item
        out = dict(item)
        out["directive"] = released_text(t)
        # `reason` is the back-compat directive+why string synthesized at build
        # time ("Hold through the print…"); keep it in step after the release.
        out["reason"] = f"{out['directive']} {out.get('why', '')}".strip()
        _now = now.astimezone(ET) if getattr(now, "tzinfo", None) is not None else now
        # The entry gate holds a Fed Policy event's names only on its own day.
        _same_day = item.get("_event_date") == _now.date()
        out["trigger"] = _TRIGGER_AFTER_RELEASE + (
            _FED_HELD_TAIL
            if item.get("_event_category") == _FED_CATEGORY and _same_day else ""
        )
        return out
    except Exception:
        return item


def post_rules_caption(released, time_et) -> str:
    """Caption above the Post-Event Decision Rules; names the event's own time."""
    if released:
        # PostRulesCaptionAfterOpen: a rule that says "pre-market" reads "check now" itself once
        # that window has passed (`premarket_window_passed`), so the caption says so too.
        return ("The number is out: apply these rules now. Where a rule says pre-market, it "
                "means the next pre-market window; if that has passed, the rule says to check now.")
    hm = _parse_hhmm(time_et)
    when = f" ({hm[0]:02d}:{hm[1]:02d} ET)" if hm else ""
    return (
        f"These rules apply when the release drops{when}. "
        "Have a plan before the release — not after."
    )


def pre_event_view(released) -> dict:
    """Render flags for a Pre-Event Playbook: once the release has passed the
    expander is not auto-expanded and the header says so. `protect_delta_on`
    has had no reader since Q8 (2026-12-30: the 🛡️ PROTECT tile carries no
    delta, the playbook sizes no sale); it is kept for its pinned tests."""
    r = bool(released)
    return {
        "protect_delta_on": not r,
        "auto_expand_ok": not r,
        "header_suffix": " (pre-release flags)" if r else "",
    }


def release_signature(events, today, now) -> frozenset:
    """Memo-signature piece for the Home Brief: one (event, date, time, released)
    tuple per HIGH-impact event dated ``today``. ``released`` is
    ``release_passed(...)`` (True / False / None when the time is unknown), so
    the signature changes exactly when a same-day release time passes and the
    memoized Brief is rebuilt with post-release wording; time passing with no
    release in between leaves it unchanged. Never raises: unreadable input
    gives an empty signature.

    Not wired: folding this into Home's `_synth_sig` would move the G-07 same-day
    lift earlier (a gate-timing change), not just wording. See bug register Macro."""
    from stock_analyzer.macro_calendar import HIGH
    out = []
    try:
        for e in (events or []):
            if not isinstance(e, dict) or e.get("date") != today or e.get("impact") != HIGH:
                continue
            out.append((
                str(e.get("event")), str(e.get("date")), str(e.get("time_et")),
                release_passed(e.get("date"), e.get("time_et"), now),
            ))
    except Exception:
        return frozenset()
    return frozenset(out)

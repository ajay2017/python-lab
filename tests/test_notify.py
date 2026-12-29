"""Tests for stock_analyzer/notify.py — the Resend HTTP email delivery layer
(protective-alert, pullback-awareness, buy-picks, daily-action, intraday-entry,
weekly-debrief, and monthly-intelligence emails). Previously zero test
coverage despite real subject-line branching logic. Pure: every render_*
function is a pure string builder; the ONE I/O boundary is
`send_email_resend`'s `requests.post` call, mocked below via
`unittest.mock.patch`.
"""
from unittest.mock import patch, MagicMock

import pytest

from stock_analyzer import notify

pytestmark = pytest.mark.fast


# ─── _sizing_cap_note (F-255 net-capital cap wiring, 2026-08-25) ────────────

def test_sizing_cap_note_silent_when_nothing_set():
    assert notify._sizing_cap_note({}) == ""


def test_sizing_cap_note_ceiling_capped_only():
    note = notify._sizing_cap_note({"ceiling_capped": True, "uncapped_shares": 50})
    assert "single-name limit" in note
    assert "net capital" not in note


def test_sizing_cap_note_capital_capped_only():
    note = notify._sizing_cap_note({"capital_capped": True, "capital_pct": 24.5})
    assert "net capital" in note
    assert "24%" in note
    assert "single-name limit" not in note


def test_sizing_cap_note_both_ceiling_and_capital_capped_render_both():
    """A size can be trimmed by the book ceiling AND further by the SEPARATE
    net-capital cap (risk.position_sizing applies capital AFTER ceiling) — both
    true facts must render, not just the first-matched one."""
    note = notify._sizing_cap_note({
        "ceiling_capped": True, "uncapped_shares": 80,
        "capital_capped": True, "capital_pct": 24.0,
    })
    assert "single-name limit" in note
    assert "net capital" in note


def test_sizing_cap_note_capital_infeasible():
    note = notify._sizing_cap_note({"capital_infeasible": True, "one_share_capital_pct": 30.0})
    assert "No size suggested" in note
    assert "30%" in note
    assert "net capital" in note


def test_sizing_cap_note_ceiling_infeasible_unchanged():
    note = notify._sizing_cap_note({"ceiling_infeasible": True, "one_share_pct": 20.0})
    assert "No size suggested" in note
    assert "20%" in note
    assert "book" in note


def test_sizing_cap_note_stop_infeasible_unchanged():
    note = notify._sizing_cap_note({"stop_infeasible": True, "stop_at": 95.0})
    assert "No size suggested" in note
    assert "95.00" in note


def test_sizing_cap_note_capital_infeasible_takes_priority_over_stop_when_both_present():
    """Defensive — real callers never set two terminal reasons at once (see
    daily_briefing._position_size_for_render's own branching), but the check
    ORDER must not silently swallow capital_infeasible if it ever did."""
    note = notify._sizing_cap_note({
        "capital_infeasible": True, "one_share_capital_pct": 40.0,
        "stop_infeasible": True, "stop_at": 10.0,
    })
    assert "net capital" in note
    assert "40%" in note


# ─── render_alert_email ──────────────────────────────────────────────────────

def test_render_alert_email_subject_with_hard_alerts():
    alerts = [{"ticker": "AAPL", "kind": "stop_breach", "directive": "Sell now"}]
    subject, body = notify.render_alert_email(alerts, "2026-01-15 08:00:00")
    assert "1 protective action" in subject
    assert "AAPL" in subject
    assert "STOP BREACH" in body


def test_render_alert_email_subject_velocity_only_singular():
    vel = [{"ticker": "MSFT", "delta": -5.0, "n_days": 3}]
    subject, body = notify.render_alert_email([], "2026-01-15 08:00:00", velocity_alerts=vel)
    assert "1 WATCH accelerating" in subject
    assert "MSFT" in subject


def test_render_alert_email_subject_velocity_only_plural():
    vel = [
        {"ticker": "MSFT", "delta": -5.0, "n_days": 3},
        {"ticker": "NVDA", "delta": -3.0, "n_days": 2},
    ]
    subject, body = notify.render_alert_email([], "2026-01-15 08:00:00", velocity_alerts=vel)
    assert "2 WATCH signals accelerating" in subject


def test_render_alert_email_body_escapes_html():
    alerts = [{"ticker": "<script>", "kind": "stop_breach", "directive": "x"}]
    _, body = notify.render_alert_email(alerts, "2026-01-15 08:00:00")
    assert "<script>" not in body
    assert "&lt;script&gt;" in body


# ─── render_alert_email — split_withheld (D1) ────────────────────────────────
# A split-withheld-only run (no hard alerts, no velocity) must still produce
# a sendable email -- render_alert_email requires ONE of the three to be
# non-empty per its own contract, and this is the case that closes the
# "silent filter" this finding exists to prevent: without it, the disclosure
# that a signal was withheld would itself go unreported.

def test_render_alert_email_subject_split_withheld_only_singular():
    subject, body = notify.render_alert_email(
        [], "2026-01-15 08:00:00", split_withheld=["AAA"],
    )
    assert "signal withheld" in subject
    assert "AAA" in subject
    assert "AAA" in body


def test_render_alert_email_subject_split_withheld_only_plural():
    subject, _ = notify.render_alert_email(
        [], "2026-01-15 08:00:00", split_withheld=["AAA", "BBB"],
    )
    assert "signals withheld" in subject
    assert "AAA" in subject and "BBB" in subject


def test_render_alert_email_hard_alerts_take_subject_priority_over_split_withheld():
    alerts = [{"ticker": "AAPL", "kind": "stop_breach", "directive": "Sell now"}]
    subject, body = notify.render_alert_email(
        alerts, "2026-01-15 08:00:00", split_withheld=["ZZZ"],
    )
    assert "protective action" in subject
    assert "signal withheld" not in subject
    # But the disclosure must still appear somewhere in the body, not vanish
    # just because a hard alert took the subject line.
    assert "ZZZ" in body
    assert "unaccounted stock split" in body


def test_render_alert_email_velocity_takes_subject_priority_over_split_withheld():
    vel = [{"ticker": "MSFT", "delta": -5.0, "n_days": 3}]
    subject, body = notify.render_alert_email(
        [], "2026-01-15 08:00:00", velocity_alerts=vel, split_withheld=["ZZZ"],
    )
    assert "WATCH accelerating" in subject
    assert "signal withheld" not in subject
    assert "ZZZ" in body


def test_render_alert_email_split_withheld_body_escapes_html():
    _, body = notify.render_alert_email(
        [], "2026-01-15 08:00:00", split_withheld=["<script>"],
    )
    assert "<script>" not in body
    assert "&lt;script&gt;" in body


def test_render_alert_email_no_split_withheld_omits_the_section():
    _, body = notify.render_alert_email([{"ticker": "AAPL", "kind": "stop_breach"}], "2026-01-15 08:00:00")
    assert "SIGNAL WITHHELD" not in body


# ─── render_test_email ───────────────────────────────────────────────────────

def test_render_test_email_includes_count_and_fixed_subject():
    subject, body = notify.render_test_email(3, "2026-01-15 08:00:00")
    assert subject == "DRISHTA · alerts pipeline test — delivery OK"
    assert ">3<" in body


def test_render_test_email_singular_plural_wording():
    _, body_one = notify.render_test_email(1, "2026-01-15 08:00:00")
    _, body_many = notify.render_test_email(2, "2026-01-15 08:00:00")
    assert "action today" in body_one
    assert "actions today" in body_many


# ─── render_pullback_email ───────────────────────────────────────────────────

def test_render_pullback_email_basic_subject():
    pb = {"index_pct": -2.5, "book_implied_pct": -3.0, "mult": 1.2, "severity": "moderate", "exposed": ["AAPL"]}
    subject, body = notify.render_pullback_email(pb, "2026-01-15 08:00:00")
    assert "-2.5%" in subject
    assert "AAPL" in body
    assert "1.2" in body


def test_render_pullback_email_no_book_data_omits_book_line():
    pb = {"index_pct": -1.5}
    _, body = notify.render_pullback_email(pb, "2026-01-15 08:00:00")
    assert "market exposure" not in body


# ─── render_buy_picks_email ──────────────────────────────────────────────────

def _pick(ticker="AAA", composite_score=75.0, score=80.0, sector="Tech", conviction="High",
          day_change=1.0, thesis="Strong momentum", sizing=None):
    return {
        "ticker": ticker, "composite_score": composite_score, "score": score,
        "sector": sector, "conviction": conviction, "day_change": day_change,
        "thesis": thesis, "composite_label": "Buy",
        "sizing": sizing or {"entry_lo": 100.0, "entry_hi": 105.0, "shares": 10,
                              "total_cost": 1020.0, "stop": 95.0, "port_pct": 2.0},
    }


def test_render_buy_picks_email_subject_and_card_content():
    picks = [_pick()]
    subject, body = notify.render_buy_picks_email(picks, "2026-01-15 08:00:00")
    assert "1 buy setup today" in subject
    assert "AAA" in body
    assert "Buy in" in body
    assert "stop" in body


def test_render_buy_picks_email_multiple_picks_plural_subject():
    picks = [_pick(ticker="AAA"), _pick(ticker="BBB")]
    subject, _ = notify.render_buy_picks_email(picks, "2026-01-15 08:00:00")
    assert "2 buy setups today" in subject


# ─── render_daily_action_email — 3 subject-line formats ─────────────────────

def test_render_daily_action_email_subject_with_exit_alerts():
    top_pick = _pick(ticker="AAA", composite_score=75.0)
    exit_alerts = [{"ticker": "ZZZ", "signal_type": "EXIT"}]
    subject, _ = notify.render_daily_action_email(top_pick, exit_alerts, [], "2026-01-15 08:00:00")
    assert subject == "DRISHTA · Exit ZZZ + Enter AAA"


def test_render_daily_action_email_subject_with_composite_no_exits():
    top_pick = _pick(ticker="AAA", composite_score=82.0)
    subject, _ = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert subject == "DRISHTA · Act on AAA — 82/100"


def test_render_daily_action_email_subject_fallback_no_composite():
    top_pick = _pick(ticker="AAA", composite_score=None)
    subject, _ = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert subject == "DRISHTA · Morning action: AAA"


def test_render_daily_action_email_high_conviction_badge():
    from stock_analyzer.constants import SCAN_TOP_PICK_MIN_COMPOSITE
    top_pick = _pick(ticker="AAA", composite_score=float(SCAN_TOP_PICK_MIN_COMPOSITE))
    _, body = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert "HIGH CONVICTION" in body


def test_render_daily_action_email_moderate_badge_below_threshold():
    from stock_analyzer.constants import SCAN_TOP_PICK_MIN_COMPOSITE
    top_pick = _pick(ticker="AAA", composite_score=float(SCAN_TOP_PICK_MIN_COMPOSITE) - 1)
    _, body = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert "MODERATE" in body


def test_render_daily_action_email_other_picks_rendered():
    top_pick = _pick(ticker="AAA")
    other = [_pick(ticker="BBB", composite_score=60.0)]
    _, body = notify.render_daily_action_email(top_pick, [], other, "2026-01-15 08:00:00")
    assert "BBB" in body
    assert "OTHER 🏠 GROW TODAY PICKS" in body and "OTHER SETUPS" not in body


# ─── footer basis line (ETF-support Phase 2b, Opus-review follow-up) ────────
# A stock pick clears a momentum gate AND the sector/concentration/macro
# checks; an ETF pick has no momentum score and runs NO sector gate at all
# (its card shows "Other" sector by design) -- claiming either check ran for
# an ETF pick in the email footer would be false.

def test_render_daily_action_email_footer_stock_pick_claims_momentum_and_sector():
    top_pick = _pick(ticker="AAA")   # no asset_type key -- a stock pick
    _, body = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert "Composite + momentum both confirm" in body
    assert "tone, sector" in body


def test_render_daily_action_email_footer_etf_pick_does_not_claim_momentum_or_sector():
    top_pick = {**_pick(ticker="SPY"), "asset_type": "etf"}
    _, body = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert "Composite + momentum both confirm" not in body
    assert "tone, sector" not in body
    assert "AUM, macro" in body
    assert "Composite confirms the pick" in body


# ─── footer news disclosure (news chunk 3b) ──────────────────────────────────

_OUTAGE_LINE = "News feed unavailable this run"


def test_footer_default_has_no_news_line_and_new_wording():
    _, body = notify.render_daily_action_email(_pick(ticker="AAA"), [], [], "2026-01-15 08:00:00")
    assert "all gates cleared" not in body
    assert "the tone, sector, concentration, macro and negative-news checks cleared." in body
    assert _OUTAGE_LINE not in body
    assert "couldn&#x27;t be checked" not in body and "couldn't be checked" not in body


def test_footer_outage_state_adds_feed_line():
    _, body = notify.render_daily_action_email(
        _pick(ticker="AAA"), [], [], "2026-01-15 08:00:00",
        news_feed={"state": "outage", "unavailable": []})
    assert _OUTAGE_LINE in body
    assert "negative-news check" in body
    assert "negative-news checks cleared" not in body
    assert "concentration and macro checks cleared" in body


def test_footer_unavailable_ticker_adds_ticker_line():
    _, body = notify.render_daily_action_email(
        _pick(ticker="AAA"), [], [], "2026-01-15 08:00:00",
        news_feed={"state": "ok", "unavailable": ["AAA"]})
    assert "News for AAA couldn" in body
    assert _OUTAGE_LINE not in body
    assert "negative-news checks cleared" not in body


def test_footer_ok_state_other_ticker_unavailable_no_line():
    _, body = notify.render_daily_action_email(
        _pick(ticker="AAA"), [], [], "2026-01-15 08:00:00",
        news_feed={"state": "ok", "unavailable": ["ZZZ"]})
    assert "News for" not in body
    assert _OUTAGE_LINE not in body


def test_footer_etf_pick_says_negative_news_not_applied():
    top_pick = {**_pick(ticker="SPY"), "asset_type": "etf"}
    for feed in (None, {"state": "outage", "unavailable": ["SPY"]}):
        _, body = notify.render_daily_action_email(
            top_pick, [], [], "2026-01-15 08:00:00", news_feed=feed)
        assert ("Composite confirms the pick; AUM, macro, and same-index-duplicate "
                "checks cleared. Negative-news check isn't applied to ETF picks yet.") in body
        assert "negative-news check" not in body.replace("Negative-news check isn", "")
        assert _OUTAGE_LINE not in body
        assert "News for SPY" not in body


def test_footer_note_ticker_is_escaped():
    _, body = notify.render_daily_action_email(
        _pick(ticker="A<&B"), [], [], "2026-01-15 08:00:00",
        news_feed={"state": "ok", "unavailable": ["A<&B"]})
    assert "News for A&lt;&amp;B couldn" in body
    assert "News for A<" not in body


def test_cron_runner_passes_news_feed_to_morning_email():
    import ast
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "cron_runner.py").read_text(encoding="utf-8")
    calls = [n for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "render_daily_action_email"]
    assert calls, "render_daily_action_email call not found"
    assert all("news_feed" in {k.arg for k in c.keywords} for c in calls)


def test_pick_news_note_unit():
    from stock_analyzer.news_feed import pick_news_note
    assert pick_news_note(None, "AAA") is None
    assert pick_news_note({"state": "ok", "unavailable": []}, "AAA") is None
    assert pick_news_note({"state": "thin", "unavailable": []}, "AAA") is None
    assert pick_news_note({"state": "outage", "unavailable": []}, "AAA") == (
        "News feed unavailable this run — the negative-news check didn't run on this pick.")
    assert pick_news_note({"state": "ok", "unavailable": ["AAA"]}, "aaa") == (
        "News for AAA couldn't be checked this run — the negative-news check didn't run on it.")
    assert pick_news_note({"state": "ok", "unavailable": ["ZZZ"]}, "AAA") is None
    assert pick_news_note({"state": "thin", "unavailable": ["AAA"]}, "AAA") == (
        "News for AAA couldn't be checked this run — the negative-news check didn't run on it.")


# ─── _exit_check_unavailable_banner / exit_check_unavailable wiring ─────────
# (2026-09-24 app review, Top-5 #1 / A1 — the fabricated-all-clear fix)

def test_exit_check_unavailable_banner_always_renders_when_called():
    banner = notify._exit_check_unavailable_banner()
    assert "COULD NOT CHECK FOR EXITS" in banner
    assert "NOT a clean check" in banner


def test_daily_action_email_silent_by_default_no_exits_no_failure():
    """The ordinary, healthy day: no exit alerts, check succeeded — neither
    the real exit banner nor the unavailable banner should render."""
    top_pick = _pick(ticker="AAA")
    _, body = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert "HANDLE EXITS BEFORE ENTERING" not in body
    assert "COULD NOT CHECK FOR EXITS" not in body


def test_daily_action_email_discloses_when_exit_check_failed():
    top_pick = _pick(ticker="AAA")
    _, body = notify.render_daily_action_email(
        top_pick, [], [], "2026-01-15 08:00:00", exit_check_unavailable=True,
    )
    assert "COULD NOT CHECK FOR EXITS" in body
    assert "HANDLE EXITS BEFORE ENTERING" not in body


def test_daily_action_email_real_exit_alerts_take_priority_over_unavailable_flag():
    """A caller bug could theoretically pass both a populated exit_alerts
    list AND exit_check_unavailable=True — real, named alerts must win; the
    generic 'could not check' banner must never bury a specific ticker."""
    top_pick = _pick(ticker="AAA")
    exit_alerts = [{"ticker": "ZZZ", "signal_type": "EXIT"}]
    _, body = notify.render_daily_action_email(
        top_pick, exit_alerts, [], "2026-01-15 08:00:00", exit_check_unavailable=True,
    )
    assert "HANDLE EXITS BEFORE ENTERING" in body
    assert "ZZZ" in body
    assert "COULD NOT CHECK FOR EXITS" not in body


def test_daily_action_email_sizing_text_unchanged_when_exit_check_unavailable():
    """The disclosure must never alter the suggested share size — same
    invariant as the book_drift banner's own equivalent test."""
    top_pick = _pick(ticker="AAA")
    _, body_ok     = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    _, body_failed = notify.render_daily_action_email(
        top_pick, [], [], "2026-01-15 08:00:00", exit_check_unavailable=True,
    )
    for body in (body_ok, body_failed):
        assert "10 shares" in body
        assert "2.0% of book" in body


# ─── _book_drift_banner (F-252 follow-up, 2026-08-24) ────────────────────────

def test_book_drift_banner_silent_for_none():
    assert notify._book_drift_banner(None) == ""


@pytest.mark.parametrize("state", ["unknown", "stale_clean", "awaiting_sync", "none"])
def test_book_drift_banner_silent_for_non_drift_states(state):
    """Deliberately diverges from the in-app Home banner, which also renders
    on 'unknown' -- this is a PUSH surface, so silence never asserts
    cleanliness, and rendering 'unknown' on every push email a user with no
    broker linked receives would be exactly the amber-fatigue this module's
    docstrings warn against. Fire only on state == 'drift'."""
    assert notify._book_drift_banner({"state": state}) == ""


def test_book_drift_banner_renders_for_drift_with_impact():
    banner = notify._book_drift_banner({"state": "drift", "impact": {"overstated": 500.0}})
    assert "disagrees with your broker" in banner
    assert "$500" in banner


def test_book_drift_banner_renders_without_fabricating_a_number_when_impact_absent():
    banner = notify._book_drift_banner({"state": "drift"})
    assert "disagrees with your broker" in banner
    assert "$" not in banner


def test_book_drift_banner_ignores_non_dict_input():
    """Defensive: a non-dict verdict (e.g. a stray string or list from a
    caller bug) must render silent, not raise."""
    assert notify._book_drift_banner("drift") == ""
    assert notify._book_drift_banner([]) == ""


# ─── render_daily_action_email / render_intraday_entry_email — book_drift wiring ──

def test_daily_action_email_omits_drift_banner_by_default():
    top_pick = _pick(ticker="AAA")
    _, body = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00")
    assert "disagrees with your broker" not in body


def test_daily_action_email_shows_drift_banner_when_state_is_drift():
    top_pick = _pick(ticker="AAA")
    _, body = notify.render_daily_action_email(
        top_pick, [], [], "2026-01-15 08:00:00",
        book_drift={"state": "drift", "impact": {"overstated": 500.0}},
    )
    assert "disagrees with your broker" in body


def test_daily_action_email_sizing_text_unchanged_regardless_of_drift_state():
    """The core invariant: this annotation must never alter the suggested
    share size, whichever drift state is passed in."""
    top_pick = _pick(ticker="AAA")
    _, body_none    = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00", book_drift=None)
    _, body_unknown = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00", book_drift={"state": "unknown"})
    _, body_drift   = notify.render_daily_action_email(top_pick, [], [], "2026-01-15 08:00:00", book_drift={"state": "drift", "impact": {}})
    for body in (body_none, body_unknown, body_drift):
        assert "~10 shares" in body
        assert "2.0% of book" in body


def test_intraday_entry_email_omits_drift_banner_by_default():
    entries = [_entry()]
    _, body = notify.render_intraday_entry_email(entries, -1.0, "2026-01-15 08:00:00")
    assert "disagrees with your broker" not in body


def test_intraday_entry_email_shows_drift_banner_when_state_is_drift():
    entries = [_entry()]
    _, body = notify.render_intraday_entry_email(
        entries, -1.0, "2026-01-15 08:00:00",
        book_drift={"state": "drift", "impact": {"overstated": 200.0}},
    )
    assert "disagrees with your broker" in body


# ─── render_intraday_entry_email ─────────────────────────────────────────────

def _entry(ticker="AAA", intraday_drop_pct=-4.0, current_price=96.0, open_price=100.0, composite_score=70.0):
    return {
        "ticker": ticker, "intraday_drop_pct": intraday_drop_pct,
        "current_price": current_price, "open_price": open_price,
        "composite_score": composite_score, "sector": "Tech",
        "sizing": {"entry_lo": 90.0, "entry_hi": 95.0, "stop": 85.0},
    }


def test_render_intraday_entry_email_single_entry_subject():
    entries = [_entry()]
    subject, body = notify.render_intraday_entry_email(entries, -1.0, "2026-01-15 08:00:00")
    assert "Entry window: AAA down 4.0% from open" in subject
    assert "SPY" in body


def test_render_intraday_entry_email_multi_entry_subject():
    entries = [_entry(ticker="AAA"), _entry(ticker="BBB")]
    subject, _ = notify.render_intraday_entry_email(entries, None, "2026-01-15 08:00:00")
    assert subject == "DRISHTA · 2 entry windows now — AAA leads"


def test_render_intraday_entry_email_no_spy_drop_omits_spy_line():
    entries = [_entry()]
    _, body = notify.render_intraday_entry_email(entries, None, "2026-01-15 08:00:00")
    assert "SPY" not in body


# ─── render_intraday_entry_email — G-35 stop distance + excluded footer ─────

def test_intraday_card_shows_how_far_the_stop_is_below_now():
    e = dict(_entry(current_price=96.0), stop_distance_pct=11.5)
    _, body = notify.render_intraday_entry_email([e], None, "2026-01-15 08:00:00")
    assert "stop $85.00 (11.5% below now)" in body


def test_intraday_card_without_stop_distance_keeps_the_plain_stop():
    _, body = notify.render_intraday_entry_email([_entry()], None, "2026-01-15 08:00:00")
    assert "stop $85.00" in body and "below now" not in body


def test_intraday_footer_names_each_exclusion_kind_with_escaped_tickers():
    ex = [{"ticker": "BAD", "why": "below_stop", "current_price": 99.8, "stop": 101.2},
          {"ticker": "NOS", "why": "stop_unknown", "current_price": 95.0, "stop": None},
          {"ticker": "<b>X</b>", "why": "no_price", "current_price": None, "stop": None}]
    _, body = notify.render_intraday_entry_email(
        [_entry()], None, "2026-01-15 08:00:00", excluded=ex)
    flat = body.replace("&#x27;", "'").replace("&#39;", "'")
    assert "Not an entry: BAD is now $99.80, below the $101.20 stop this morning's pick set." in flat
    assert "Not an entry: NOS has no stop from this morning's pick, so no entry is sent." in flat
    assert "Not checked: &lt;b&gt;X&lt;/b&gt; had no live price at this run." in flat
    assert "<b>X</b>" not in body


def test_intraday_footer_has_no_exclusion_block_when_none_given():
    for ex in (None, []):
        _, body = notify.render_intraday_entry_email(
            [_entry()], None, "2026-01-15 08:00:00", excluded=ex)
        assert "Not an entry" not in body and "Not checked" not in body


def test_intraday_footer_no_longer_claims_it_cleared_all_gates():
    _, body = notify.render_intraday_entry_email([_entry()], None, "2026-01-15 08:00:00")
    flat = " ".join(body.split())
    assert "cleared all gates this morning (composite + tone + sector + macro)" not in flat
    _flat = flat.replace("&#x27;", "'").replace("&#39;", "'")
    assert "passed today's buy checks" in _flat
    assert "portfolio beta" in _flat and "are still above each pick's stop" in _flat


def test_intraday_card_prints_under_a_tenth_of_a_percent_stop_distance():
    for sd, txt in ((0.0, "(&lt;0.1% below now)"), (0.09, "(&lt;0.1% below now)"),
                    (0.1, "(0.1% below now)")):
        e = dict(_entry(current_price=96.0), stop_distance_pct=sd)
        _, body = notify.render_intraday_entry_email([e], None, "2026-01-15 08:00:00")
        assert txt in body


def test_intraday_card_prints_the_stop_the_check_used_not_the_sizing_stop():
    e = dict(_entry(current_price=96.0), stop=92.5, stop_distance_pct=3.6)
    _, body = notify.render_intraday_entry_email([e], None, "2026-01-15 08:00:00")
    assert "stop $92.50 (3.6% below now)" in body and "stop $85.00" not in body


def test_intraday_footer_open_based_no_size_and_unreadable_wording():
    ex = [{"ticker": "ETF", "why": "below_stop", "current_price": 90.0, "stop": 92.0,
           "stop_basis": "open"},
          {"ticker": "NSZ", "why": "no_size", "current_price": 95.0, "stop": None},
          {"ticker": "UNR", "why": "unreadable", "current_price": None, "stop": None}]
    _, body = notify.render_intraday_entry_email(
        [_entry()], None, "2026-01-15 08:00:00", excluded=ex)
    flat = body.replace("&#x27;", "'").replace("&#39;", "'")
    assert "Not an entry: ETF is now $90.00, below the $92.00 stop measured from today's open." in flat
    assert "Not an entry: NSZ had no share size this morning, so no entry is sent." in flat
    assert "Not checked: UNR's pick couldn't be read at this run." in flat


# ─── _email_md_inline ─────────────────────────────────────────────────────────

def test_email_md_inline_bold():
    assert notify._email_md_inline("this is **bold** text") == "this is <strong>bold</strong> text"


def test_email_md_inline_italic():
    assert notify._email_md_inline("this is *italic* text") == "this is <em>italic</em> text"


def test_email_md_inline_both():
    result = notify._email_md_inline("**bold** and *italic*")
    assert result == "<strong>bold</strong> and <em>italic</em>"


def test_email_md_inline_no_markdown_passthrough():
    assert notify._email_md_inline("plain text") == "plain text"


def test_email_md_inline_escapes_html_metacharacters():
    # 2026-09-01 audit finding: this used to interpolate raw text with no
    # escaping. P/E comparisons ("<", ">") and tickers like "AT&T" must not
    # be interpreted as HTML.
    result = notify._email_md_inline("P/E < 15 & **AT&T** rated Buy")
    assert "<strong>" in result and "</strong>" in result  # markdown still converts
    assert "P/E &lt; 15 &amp; " in result
    assert result.count("<strong>AT&amp;T</strong>") == 1


# ─── _email_section ───────────────────────────────────────────────────────────

def test_email_section_falsy_content_returns_empty_string():
    assert notify._email_section("Title", "", {}) == ""
    assert notify._email_section("Title", None, {}) == ""


def test_email_section_renders_title_and_paragraph():
    result = notify._email_section("What happened", "Some content here.", {"What happened": "#3b82f6"})
    assert "What happened" in result
    assert "Some content here." in result
    assert "#3b82f6" in result


def test_email_section_renders_bullet_list():
    result = notify._email_section("Patterns", "• first item\n• second item", {})
    assert "<ul" in result
    assert "<li" in result
    assert "first item" in result
    assert "second item" in result


# ─── render_debrief_email — inner _pct_cell via public surface ──────────────

def _debrief(perf=5.0, spy=2.0, alpha=3.0):
    return {
        "week_ending": "2026-01-17", "generated_at": "2026-01-17T00:00:00",
        "performance_pct": perf, "spy_pct": spy, "alpha_pct": alpha,
        "section_facts": "Facts here.", "section_decisions": "",
        "section_patterns": "", "section_watchnext": "",
    }


def test_render_debrief_email_pct_cell_normal_positive_value():
    html = notify.render_debrief_email(_debrief(perf=5.0))
    assert "+5.0%" in html
    assert "#16a34a" in html  # green for positive


def test_render_debrief_email_pct_cell_normal_negative_value():
    html = notify.render_debrief_email(_debrief(perf=-3.0))
    assert "-3.0%" in html
    assert "#dc2626" in html  # red for negative


def test_render_debrief_email_pct_cell_none_renders_na():
    # perf itself gates whether the whole tile row renders at all (None perf
    # -> the row is omitted entirely, not rendered with N/A cells) -- so to
    # exercise _pct_cell's None branch we need perf present and spy/alpha None.
    html = notify.render_debrief_email(_debrief(perf=5.0, spy=None, alpha=None))
    assert "N/A" in html


def test_render_debrief_email_pct_cell_nan_renders_na_not_nan():
    html = notify.render_debrief_email(_debrief(perf=float("nan")))
    assert "nan" not in html.lower() or "N/A" in html
    assert "N/A" in html


def test_render_debrief_email_pct_cell_zero_boundary_is_not_none():
    # 0.0 is falsy but must NOT be treated as missing -- v >= 0 -> green, "+0.0%".
    html = notify.render_debrief_email(_debrief(perf=0.0))
    assert "+0.0%" in html
    assert "#16a34a" in html


def test_render_debrief_email_week_had_trades_shows_warning():
    html = notify.render_debrief_email(_debrief(), week_had_trades=True)
    assert "Trades occurred this week" in html


# ─── render_debrief_email — C7 (metrics_version 2, period_attribution engine) ──

def _v2(perf=-11.5, spy=1.0, alpha=-12.5, **kw):
    d = _debrief(perf=perf, spy=spy, alpha=alpha)
    d["metrics_version"] = 2
    d.update(kw)
    return d


_PERIOD = {"d0": "2026-10-09", "d1": "2026-10-12", "max_leverage": 2.4, "result_reason": None}


def test_v2_email_tiles_label_account_spy_and_vs_spy_pp():
    html = notify.render_debrief_email(_v2(), period=_PERIOD)
    assert ">Account<" in html and ">S&P 500<" in html
    assert "vs SPY" in html
    assert "net equity · 2026-10-09→2026-10-12 close" in html
    assert "same dates · SPY" in html
    assert "-11.5%" in html and "-12.5pp" in html
    assert "equity positions" not in html and "Mon&#8202;" not in html
    assert "Trades occurred this week" not in html


def test_v2_footnote_names_reports_and_leverage_sentence():
    html = notify.render_debrief_email(_v2(), period=_PERIOD)
    assert "net-equity change, flow-adjusted" in html
    assert "Reports → Performance Review → Last week" in html
    assert "At up to 2.4&times; leverage" in html and "SPY is unlevered" in html


def test_v2_footnote_omits_leverage_sentence_when_unknown():
    html = notify.render_debrief_email(_v2(), period={"d0": "2026-10-09", "d1": "2026-10-12", "max_leverage": None})
    assert "leverage" not in html.split("</table>")[1].split("</p>")[0]


def test_v2_leverage_sentence_only_above_one_x_like_reports():
    for lev in (1.0, 0.8):
        html = notify.render_debrief_email(_v2(), period=dict(_PERIOD, max_leverage=lev))
        assert "leverage" not in html.split("</table>")[1].split("</p>")[0]
    html = notify.render_debrief_email(_v2(), period=dict(_PERIOD, max_leverage=1.01))
    assert "At up to 1.0&times; leverage" in html


def test_v2_tile_subtitle_uses_the_returns_own_dates_when_they_differ():
    html = notify.render_debrief_email(
        _v2(), period=dict(_PERIOD, return_d0="2026-10-02", return_d1="2026-10-09"))
    assert "net equity · 2026-10-02→2026-10-09 close" in html
    assert "2026-10-09→2026-10-12" not in html


def test_v2_unknown_result_renders_one_reason_line_and_no_tiles():
    period = dict(_PERIOD, result_reason="There is no valid account record for the session before this period.")
    html = notify.render_debrief_email(_v2(perf=None, spy=None, alpha=None), period=period)
    assert "Account result unknown — There is no valid account record" in html
    assert "<table width='100%'" not in html
    assert "vs SPY" not in html


def test_v2_unknown_result_reason_is_escaped():
    html = notify.render_debrief_email(_v2(perf=None), period={"result_reason": "<b>x</b> & y"})
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in html and "<b>x</b>" not in html


def test_v2_week_over_week_delta_only_when_prior_has_same_version():
    same = notify.render_debrief_email(_v2(), prior={"alpha_pct": -2.5, "metrics_version": 2}, period=_PERIOD)
    assert "vs last wk" in same
    older = notify.render_debrief_email(_v2(), prior={"alpha_pct": -2.5, "metrics_version": 1}, period=_PERIOD)
    assert "vs last wk" not in older
    legacy = notify.render_debrief_email(_v2(), prior={"alpha_pct": -2.5}, period=_PERIOD)
    assert "vs last wk" not in legacy
    nan_ver = notify.render_debrief_email(_v2(), prior={"alpha_pct": -2.5, "metrics_version": float("nan")},
                                          period=_PERIOD)
    assert "vs last wk" not in nan_ver


def test_v1_email_output_is_unchanged_by_the_new_period_argument():
    base = notify.render_debrief_email(_debrief())
    assert notify.render_debrief_email(_debrief(), period=_PERIOD) == base
    assert "equity positions" in base and "Alpha (unadjusted)" in base


def test_v1_week_over_week_delta_still_shown_between_legacy_rows():
    html = notify.render_debrief_email(_debrief(), prior={"alpha_pct": 1.0})
    assert "vs last wk" in html


# ─── render_intelligence_email — inner _alpha_html (NaN guard) ──────────────

def _report(engine_alpha=5.0, acted=3, missed=1):
    return {
        "period_start": "2026-01-01", "period_end": "2026-01-31",
        "generated_at": "2026-02-01", "engine_alpha_pct": engine_alpha,
        "acted_count": acted, "missed_count": missed,
        "section_entry_quality": "Entry text.", "section_signal_discipline": "",
        "section_patterns": "",
    }


def test_render_intelligence_email_alpha_html_none_renders_na():
    html = notify.render_intelligence_email(_report(engine_alpha=None))
    assert "N/A" in html


def test_render_intelligence_email_alpha_html_nan_renders_na_not_nan():
    # This is the bonus fix under test: NaN must render as N/A, not "+nan%".
    html = notify.render_intelligence_email(_report(engine_alpha=float("nan")))
    assert "+nan%" not in html
    assert "N/A" in html


def test_render_intelligence_email_alpha_html_normal_value():
    html = notify.render_intelligence_email(_report(engine_alpha=7.5))
    assert "+7.5 pp" in html
    assert "#16a34a" in html


def test_render_intelligence_email_alpha_html_negative_value():
    html = notify.render_intelligence_email(_report(engine_alpha=-2.5))
    assert "-2.5 pp" in html
    assert "#dc2626" in html


def test_render_intelligence_email_metric_strip_labels():
    html = notify.render_intelligence_email(_report())
    for lbl in ("Bought: avg vs SPY", "Skipped: avg vs SPY", "Names you bought", "Names you skipped"):
        assert lbl in html
    for old in ("Engine alpha (acted)", "Acted on", "Missed"):
        assert old not in html


def test_render_intelligence_email_skipped_avg_from_frozen_viz():
    rep = _report()
    rep["viz_json"] = {"flow": {}, "avg_skipped_names_alpha": -0.8}
    html = notify.render_intelligence_email(rep)
    assert "-0.8 pp" in html


def test_render_intelligence_email_skipped_avg_absent_key_reads_dash():
    for viz in (None, {"flow": {}}, "not-a-dict"):
        rep = _report(engine_alpha=None)
        rep["viz_json"] = viz
        html = notify.render_intelligence_email(rep)
        assert "Skipped: avg vs SPY" in html
        assert " pp<" not in html


def test_render_intelligence_email_skipped_avg_present_but_none_reads_na():
    rep = _report(engine_alpha=1.0)
    rep["viz_json"] = {"avg_skipped_names_alpha": None}
    html = notify.render_intelligence_email(rep)
    assert "N/A" in html


# C4b: the acted-rule footnote under the metric strip (spec section 2E)

def test_render_intelligence_email_footnote_present_for_a_current_rule_report():
    from stock_analyzer import monthly_entry_calls as mec
    viz = {"acted_rule_version": 2, "entry": {"n_open": 2, "n_unknown": 1}}
    rep = _report()
    rep["viz_json"] = viz
    html = notify.render_intelligence_email(rep)
    from stock_analyzer.util import safe_html
    assert safe_html(mec.rule_note(viz)) in html
    assert "2 name(s) whose every call was still open at the month" in html
    assert "older rule" in html
    # under the metric strip, before the first section
    assert html.index("Names you skipped") < html.index("Acted on =") < html.index("Entry text.")


def test_render_intelligence_email_footnote_absent_for_older_rows():
    for viz in (None, {"flow": {}}, {"acted_rule_version": 1}, "not-a-dict",
                {"acted_rule_version": float("nan")}):
        rep = _report()
        rep["viz_json"] = viz
        assert "Acted on =" not in notify.render_intelligence_email(rep)
    assert "Acted on =" not in notify.render_intelligence_email(_report())


def test_render_intelligence_email_footnote_is_escaped(monkeypatch):
    from stock_analyzer import monthly_entry_calls as mec
    monkeypatch.setattr(mec, "rule_note", lambda viz: "Note <b>bold</b> & \"quoted\"")
    rep = _report()
    rep["viz_json"] = {"acted_rule_version": 2}
    html = notify.render_intelligence_email(rep)
    assert "<b>bold</b>" not in html
    assert "&lt;b&gt;bold&lt;/b&gt; &amp; &quot;quoted&quot;" in html


def test_render_intelligence_email_still_open_bullets_come_through_signal_discipline():
    from stock_analyzer import monthly_entry_calls as mec
    viz = {"acted_rule_version": 2, "entry": {
        "n_open": 1, "n_unknown": 0,
        "open_names": [{"ticker": "NVDA", "rec_types": ["enter_now"], "n_calls": 1,
                        "last_call_date": "2026-11-27", "window_end": "2026-12-01"}]}}
    rep = _report()
    rep["viz_json"] = viz
    rep["section_signal_discipline"] = "Narrative.\n\n" + "\n".join(mec.signal_lines(viz))
    html = notify.render_intelligence_email(rep)
    assert html.count("<li ") == 1
    assert "NVDA: Enter Now call on Fri Nov 27" in html


# ─── send_email_resend ───────────────────────────────────────────────────────

def test_send_email_resend_missing_api_key():
    ok, detail = notify.send_email_resend(api_key="", sender="a@b.com", to="c@d.com",
                                           subject="s", html="h")
    assert ok is False
    assert "no api_key" in detail


def test_send_email_resend_missing_sender():
    ok, detail = notify.send_email_resend(api_key="key", sender="", to="c@d.com",
                                           subject="s", html="h")
    assert ok is False
    assert "no sender" in detail


def test_send_email_resend_missing_recipient():
    ok, detail = notify.send_email_resend(api_key="key", sender="a@b.com", to="",
                                           subject="s", html="h")
    assert ok is False
    assert "no recipient" in detail


@patch("stock_analyzer.notify.requests.post")
def test_send_email_resend_mocked_success(mock_post):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_post.return_value = mock_resp
    ok, detail = notify.send_email_resend(api_key="key", sender="a@b.com", to="c@d.com",
                                           subject="s", html="h")
    assert ok is True
    assert detail == ""
    mock_post.assert_called_once()


@patch("stock_analyzer.notify.requests.post")
def test_send_email_resend_mocked_failure(mock_post):
    mock_resp = MagicMock()
    mock_resp.status_code = 422
    mock_resp.text = "Invalid sender domain"
    mock_post.return_value = mock_resp
    ok, detail = notify.send_email_resend(api_key="key", sender="a@b.com", to="c@d.com",
                                           subject="s", html="h")
    assert ok is False
    assert "422" in detail
    assert "Invalid sender domain" in detail


# ─── _fmt_built_at (readable ET header stamp, 2026-10-16) ───────────────────

def test_fmt_built_at_datetime_input():
    from datetime import datetime
    assert notify._fmt_built_at(datetime(2026, 10, 16, 9, 48, 57)) == "Oct 16, 2026 · 9:48 AM"


def test_fmt_built_at_iso_string():
    assert notify._fmt_built_at("2026-10-16T09:48:57") == "Oct 16, 2026 · 9:48 AM"


def test_fmt_built_at_iso_with_offset_is_not_converted():
    # value is already ET -- the offset must not shift the wall-clock time
    assert notify._fmt_built_at("2026-10-16T15:05:00-04:00") == "Oct 16, 2026 · 3:05 PM"


def test_fmt_built_at_noon_and_midnight():
    assert notify._fmt_built_at("2026-01-02T12:00:00") == "Jan 2, 2026 · 12:00 PM"
    assert notify._fmt_built_at("2026-01-02T00:07:00") == "Jan 2, 2026 · 12:07 AM"


def test_fmt_built_at_garbage_falls_back_to_raw_prefix():
    assert notify._fmt_built_at("not-a-timestamp-at-all-xyz") == "not-a-timestamp-at-"


def test_fmt_built_at_none_falls_back():
    assert notify._fmt_built_at(None) == "None"


def test_fmt_built_at_date_only_string_never_invents_a_time():
    # cron_runner passes today_str (date only) on some lanes -- must not print "12:00 AM"
    assert notify._fmt_built_at("2026-10-16") == "Oct 16, 2026"


def test_fmt_built_at_date_object():
    from datetime import date
    assert notify._fmt_built_at(date(2026, 10, 16)) == "Oct 16, 2026"

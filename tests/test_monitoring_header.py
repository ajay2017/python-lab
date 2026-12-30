"""Sweep #38 (AwarenessOnlyText leg, owner decision 2026-12-28): 🏠 Home's Monitoring header
read "· FYI — no action needed" above a "→ ACT: Raise stop to $X" card (owner screenshot
2026-12-30, SPCX). The owner decided the header NAMES the stop to raise ("1 stop to raise
(SPCX), no trade"), and the green all-clear box and the Today's Actions tile say the same.
🧾 Summary's green "Nothing to act on today — you're clear" box is the same class (fix the
class): it names the stop raise too.

The decision lives in `stock_analyzer.monitoring_header` (pure); app.py only renders it.
Both ends are pinned: the module's outputs at their boundaries, and the app.py call sites
(source text; app.py is never imported).

No network, no DB, no streamlit.
"""
from __future__ import annotations

import pathlib

import pytest

from stock_analyzer import monitoring_header as mh

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP = (ROOT / "app.py").read_text(encoding="utf-8")


def _raise(ticker, new_stop=141.5):
    return {"ticker": ticker, "action": {"type": "TIGHTEN_ONLY", "new_stop": new_stop}}


def _watch(ticker):
    return {"ticker": ticker, "action": {"type": "WATCH"}}


# ── stop_raise_tickers ────────────────────────────────────────────────────────────────
def test_tickers_are_the_tighten_only_cards_in_card_order():
    items = [_watch("AAA"), _raise("spcx"), _raise("META"), _watch("BBB")]
    assert mh.stop_raise_tickers(items) == ["SPCX", "META"]


def test_tickers_dedupe_and_skip_malformed_rows():
    items = [_raise("SPCX"), _raise(" spcx "), "junk", None,
             {"ticker": "X", "action": "TIGHTEN_ONLY"},      # action not a dict
             {"ticker": "", "action": {"type": "TIGHTEN_ONLY"}},
             {"action": {"type": "TIGHTEN_ONLY"}},
             {"ticker": "DEF", "action": {"type": "TRIM_AND_TIGHTEN"}}]
    assert mh.stop_raise_tickers(items) == ["SPCX"]


def test_a_raise_with_no_atr_stop_still_counts():
    # the card reads "Raise stop — ATR unavailable, set manually." (still a stop to raise)
    assert mh.stop_raise_tickers([_raise("SPCX", new_stop=None)]) == ["SPCX"]


def test_no_items_or_none_means_no_tickers():
    assert mh.stop_raise_tickers([]) == []
    assert mh.stop_raise_tickers(None) == []


# ── phrase ────────────────────────────────────────────────────────────────────────────
def test_phrase_singular_and_plural():
    assert mh.stop_raise_phrase(["SPCX"]) == "1 stop to raise (SPCX)"
    assert mh.stop_raise_phrase(["SPCX", "META"]) == "2 stops to raise (SPCX, META)"
    assert mh.stop_raise_phrase([]) is None


# ── the four surfaces ─────────────────────────────────────────────────────────────────
def test_header_note_names_the_stop_or_says_no_action():
    assert mh.header_note([_watch("A"), _raise("SPCX")]) == "1 stop to raise (SPCX), no trade"
    assert mh.header_note([_watch("A")]) == "No action today"
    assert mh.header_note([]) == "No action today"


def test_all_clear_head_only_when_a_stop_is_to_raise():
    assert (mh.all_clear_head([_raise("SPCX"), _raise("META")])
            == "No trade today — 2 stops to raise (SPCX, META) below.")
    assert mh.all_clear_head([_watch("A")]) is None      # app keeps "Nothing to act on"


def test_tile_suffix():
    assert mh.tile_suffix([_raise("SPCX")]) == ", 1 stop to raise (SPCX)"
    assert mh.tile_suffix([_watch("A")]) == ""


def test_summary_line_points_home():
    assert (mh.summary_line([_raise("SPCX")])
            == "No trade today — 1 stop to raise (SPCX) on 🏠 Home.")
    assert mh.summary_line([_watch("A")]) is None
    assert mh.summary_line(None) is None


# ── app.py wiring (render-only) ───────────────────────────────────────────────────────
def test_fyi_header_text_is_gone():
    assert "FYI — no action needed" not in _APP
    assert "Monitoring / Awareness (FYI)" not in _APP


def test_home_monitoring_header_renders_the_note():
    i = _APP.index("👁️ Monitoring / Awareness ({len(_aware_bucket)})")
    assert "monitoring_header.header_note(_aware_bucket)" in _APP[i - 1500:i + 600]


def test_home_green_box_names_the_raise_before_the_calm_literal():
    i = _APP.index("✅ Nothing to act on — you're set for today.")
    j = _APP.rindex("monitoring_header.all_clear_head(_aware_bucket)", 0, i)
    assert i - j < 2500


def test_todays_actions_tile_carries_the_suffix():
    i = _APP.index("monitoring{_safe_html(_aware_sfx)} · {_resolved_n} resolved breaches<br>")
    assert "monitoring_header.tile_suffix(_act_view" in _APP[i - 1500:i]


def test_summary_green_box_checks_the_raise_first():
    i = _APP.index("Nothing to act on today</b>")
    j = _APP.rindex("monitoring_header.summary_line(", 0, i)
    assert i - j < 2500


def test_interpolated_tickers_are_escaped_on_the_html_surfaces():
    assert "{_safe_html(monitoring_header.header_note(_aware_bucket))}" in _APP
    assert "✅ {_safe_html(_mh_head)}</span>" in _APP
    assert "{_safe_html(_mh_more)}</span>" in _APP
    assert "<b style='color:#57d98a'>{_safe_html(_sm_mh_line)}</b>" in _APP

# ── review round 1 (Opus FIX-FIRST): a stop card beside today's same-name sale ─────────
def _raise_kept(ticker):
    return {"ticker": ticker,
            "action": {"type": "TIGHTEN_ONLY", "new_stop": 1.0, "under_reduce": True}}


def test_header_never_says_no_trade_beside_a_same_name_sale():
    assert (mh.header_note([_raise_kept("NVDA")])
            == "1 stop to raise (NVDA on the shares kept after today's sale)")
    assert (mh.header_note([_raise("SPCX"), _raise_kept("NVDA")])
            == "2 stops to raise (SPCX; NVDA on the shares kept after today's sale)")
    assert "no trade" not in mh.header_note([_raise("SPCX"), _raise_kept("NVDA")])


def test_under_reduce_must_be_true_not_truthy():
    row = {"ticker": "SPCX", "action": {"type": "TIGHTEN_ONLY", "under_reduce": "yes"}}
    assert mh.header_note([row]) == "1 stop to raise (SPCX), no trade"


def test_act_label_says_no_trade_only_when_a_stop_is_to_raise():
    assert mh.act_label([_raise("SPCX")]) == "✅ Act Today — no trade"
    assert mh.act_label([_watch("A")]) is None
    assert mh.act_label(None) is None


def test_act_today_header_branch_sits_before_the_you_are_set_literal():
    i = _APP.index('''_act_label  = "✅ Act Today — you're set"''')
    j = _APP.rindex("_act_label  = monitoring_header.act_label(_aware_bucket)", 0, i)
    assert i - j < 400

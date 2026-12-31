"""D1 C6 (spec c:/tmp/planner_1230/d1_c6_spec.md section 3.1 items 7-21): the D2 WATCH wording wired
through the 📋 Watchlist card, the 🏠 Grow Today card, the email and the source pins.

A buy whose own chart reads WATCH carries ONE clause inside its own reason; a card that is not a buy
carries no chart fact; the retired 📉 caption (`deterioration_warning`, `deterioration_chart_only`,
the email's "WITH CAUTION" header) is gone everywhere. The "Execute the plan" lens comes off a buy
that carries the clause. No network, no DB, no clock.

The two source pins that read app.py (test_app_*) are expected to fail until the lead lands C6's
app.py hunks (lane A holds app.py): they pin the deleted caption renders and the User Guide wording.
"""
from __future__ import annotations

import datetime
import re
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import grow_pick_card as gpc
from stock_analyzer import notify
from stock_analyzer import own_chart_hold as och
from stock_analyzer import watchlist_mirror as wm
from stock_analyzer.watchlist_advisor import build_watchlist_recommendation
from tests.test_grow_card_not_a_buy import _DAY, pick as _grow_pick
from tests.test_watchlist_advisor import _DET_CTX, _chart_data, _dated_df

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
AS_OF = datetime.date(2026, 12, 28)          # a Monday; the last completed bar is Thu 12-24

_CLAUSE_8 = ("its own chart is 8.0% below its 3-month high and under its 50-day average, "
             "short of the EXIT line that would hold it")
_LENS_MARK = "Execute the plan"
_BAD = ("**", "rates it", "WITH CAUTION")


def _card(price, ctx=None, closes=None, **kw):
    return build_watchlist_recommendation(
        "XYZ", _chart_data(price, closes=closes, **kw), entry_ctx=dict(_DET_CTX if ctx is None else ctx))


# ═══ 📋 Watchlist ENTER_NOW: the clause, the lens, no caption (items 7-9, 11) ════════════════════
def test_7_a_watch_read_buy_folds_the_clause_into_its_summary_and_drops_the_lens():
    c = _card(92.0)
    assert c["action"] == "ENTER_NOW"
    assert c["summary"].endswith(f". Every entry check passes ({_CLAUSE_8}): open the position today.")
    assert c["institutional_lens"] == ""
    assert c["deterioration_warning"] is None and "deterioration_chart_only" not in c
    for k in ("title", "summary"):
        assert not any(b in c[k] for b in _BAD), k
    assert "rates it" not in c["detail"] and "$" not in c["summary"]


def test_8_a_watch_read_buy_with_an_unchecked_note_uses_the_ran_pass_form():
    c = _card(92.0, ctx={**_DET_CTX, "news": None})                   # news unread: one unchecked note
    assert c["action"] == "ENTER_NOW" and len(c["entry_unchecked"]) == 1
    assert c["summary"].endswith(
        f". The entry checks that ran pass ({_CLAUSE_8}; 1 couldn't run, named below): "
        "open the position today.")
    assert c["institutional_lens"] == ""


def test_9_a_clean_read_buy_keeps_the_old_summary_and_the_lens_byte_for_byte():
    c = _card(100.0)
    assert c["action"] == "ENTER_NOW"
    assert c["summary"].endswith(". Every entry check passes: open the position today.")
    assert "own chart" not in c["summary"]
    assert c["institutional_lens"].startswith("The hardest discipline in investing is not the analysis")
    assert c["institutional_lens"].endswith(
        "Execute the plan. Adjust the stop as the position matures.")
    unchecked = _card(100.0, ctx={**_DET_CTX, "news": None})
    assert unchecked["summary"].endswith(
        ". The entry checks that ran pass (1 couldn't run, named below): open the position today.")


def test_11_without_an_as_of_no_clause_and_the_summary_is_the_unwired_one():
    for ctx in (None, {**_DET_CTX, "as_of": None}):
        c = build_watchlist_recommendation("XYZ", _chart_data(92.0), entry_ctx=ctx)
        assert c["action"] == "ENTER_NOW"
        assert "own chart" not in c["summary"]
        assert c["institutional_lens"].endswith("Execute the plan. Adjust the stop as the position matures.")


def test_the_legacy_card_with_no_entry_ctx_is_unchanged():
    c = build_watchlist_recommendation("XYZ", _chart_data(92.0))
    assert "own chart" not in c["summary"] and c["deterioration_warning"] is None


# ═══ held cards carry no chart fact (item 10) ═══════════════════════════════════════════════════
_BEAR = {"tone": "bear", "sp500_pct": -0.8, "available": True, "source": "home",
         "as_of": datetime.datetime(2026, 12, 28, 9, 42)}
_MACRO_HELD = {"sectors": {"Technology"}, "reasons": {"Technology": "CPI at 8:30 AM today"}}


@pytest.mark.parametrize("over", [{"tone_state": _BEAR}, {"macro_map": _MACRO_HELD}],
                         ids=["tone", "macro"])
def test_10_a_held_card_over_a_watch_chart_carries_no_chart_fact_anywhere(over):
    c = _card(92.0, ctx={**_DET_CTX, **over})
    assert c["action"] == "ENTRY_HELD" and c["hold_kind"] in ("tone", "macro")
    assert c["deterioration_warning"] is None
    texts = [str(c.get(k) or "") for k in ("title", "summary", "detail", "hold_reason", "clears_when",
                                           "institutional_lens")]
    texts += [str(x) for x in list(c["conditions_met"]) + list(c["conditions_missing"])]
    for t in texts:
        assert "own chart is" not in t and "rates it" not in t and "📉" not in t, t


# ═══ one read, page parity (items 12, 13) ═════════════════════════════════════════════════════
def test_12_the_summary_carries_the_clause_exactly_when_the_hold_read_is_a_watch_clear():
    df = _dated_df([100.0] * 70)
    stats = och.read(df, AS_OF)
    kinds = set()
    for tenth in range(780, 1010, 3):
        price = tenth / 10
        d = och.decide(stats, price)
        c = _card(price)
        if c["action"] == "ENTER_NOW":
            kinds.add("buy_watch" if och.watch_line(d) else "buy_clean")
            assert d["state"] == "clear", price                       # no buy at an EXIT price
            assert ("its own chart is" in c["summary"]) == (och.watch_line(d) is not None), price
            assert (c["institutional_lens"] == "") == (och.watch_line(d) is not None), price
        else:
            assert c["action"] == "ENTRY_HELD" and c["hold_kind"] == "deterioration", price
            assert d["state"] == "hold", price
            assert "own chart is" not in c["summary"], price
            kinds.add("held")
    assert kinds == {"buy_watch", "buy_clean", "held"}


def _friday_peak_frame():
    """70 closes of 100 ending Thu 2026-12-17, then a Friday 12-18 close of 120 (a new peak)."""
    idx = pd.bdate_range(end="2026-12-18", periods=71)
    c = pd.Series([100.0] * 70 + [120.0], index=idx)
    return pd.DataFrame({"Open": c, "High": c + 0.5, "Low": c - 0.5, "Close": c})


def test_13_the_clause_follows_the_completed_bars_across_a_weekend_and_an_after_close_visit():
    df = _friday_peak_frame()
    price = 92.0
    saw = {}
    for label, as_of in (("fri", datetime.date(2026, 12, 18)), ("sat", datetime.date(2026, 12, 19)),
                         ("sun", datetime.date(2026, 12, 20)), ("mon", datetime.date(2026, 12, 21))):
        d = och.decide(och.read(df, as_of), price)
        data = _chart_data(price)
        data["df"] = df
        c = build_watchlist_recommendation("XYZ", data, entry_ctx={**_DET_CTX, "as_of": as_of})
        want_clause = och.watch_line(d) is not None
        if d["state"] == "hold":
            assert c["action"] == "ENTRY_HELD", label
        else:
            assert c["action"] == "ENTER_NOW", label
            assert ("its own chart is" in c["summary"]) == want_clause, label
        saw[label] = d["state"], want_clause
    # Friday before the close: the 120 bar is not yet completed (peak 100, WATCH); from Saturday on it
    # is (peak 120, EXIT): Saturday, Sunday and Monday pre-open read the same bars
    assert saw["fri"] == ("clear", True)
    assert saw["sat"] == saw["sun"] == saw["mon"] == ("hold", False)


# ═══ 🏠 Grow Today pick card (item 16) ══════════════════════════════════════════════════════════
def _base_line():
    return gpc.pick_card_view(_grow_pick(), _DAY)["line"]


def test_16_a_buy_with_chart_watch_ends_its_line_with_the_clause_as_one_sentence():
    base = _base_line()
    v = gpc.pick_card_view(_grow_pick(chart_watch=_CLAUSE_8), _DAY)
    assert v["kind"] == "buy"
    assert v["line"] == base + " Its own chart is 8.0% below its 3-month high and under its 50-day " \
                               "average, short of the EXIT line that would hold it."


def test_16_a_card_that_is_not_a_buy_never_carries_the_clause():
    from tests.test_grow_card_not_a_buy import _lev_room
    p = _grow_pick(_lev_room(), chart_watch=_CLAUSE_8)
    v = gpc.pick_card_view(p, _DAY)
    assert v["kind"] == "not_today"
    assert "own chart" not in v["line"]
    from stock_analyzer import entry_day_view as edv
    assert v["line"] == edv.card_one_liner(p, _DAY)
    nd = _grow_pick(None, chart_watch=_CLAUSE_8, xref=None)
    nv = gpc.pick_card_view(nd, _DAY)
    assert nv["kind"] != "buy" and "own chart" not in nv["line"]


@pytest.mark.parametrize("junk", [None, "", 5, ["x"], {"a": 1}, True])
def test_16_a_non_string_or_empty_chart_watch_is_ignored(junk):
    assert gpc.pick_card_view(_grow_pick(chart_watch=junk), _DAY)["line"] == _base_line()


def test_16_an_empty_base_line_gives_the_sentence_alone(monkeypatch):
    from stock_analyzer import entry_day_view as edv
    monkeypatch.setattr(edv, "card_one_liner", lambda *a, **k: "")
    v = gpc.pick_card_view(_grow_pick(chart_watch="its own chart is x"), _DAY)
    assert v["kind"] == "buy" and v["line"] == "Its own chart is x."


def test_16_never_raises_on_garbage():
    for item in (None, "x", 5, [], {"chart_watch": "x"}):
        v = gpc.pick_card_view(item, _DAY)
        assert isinstance(v, dict) and "line" in v
    assert "own chart" not in gpc.pick_card_view(None, _DAY)["line"]


# ═══ the email (items 18, 19) ═══════════════════════════════════════════════════════════════════
def _email_buy(**over):
    e = {"ticker": "WLB", "score": 70.0, "price": 100.0, "rr": 2.5, "stop": 94.0, "entry_lo": 99.0,
         "entry_hi": 101.0,
         "summary": f"Score 70/100. Every entry check passes ({_CLAUSE_8} <b>): open the position today.",
         "sizing": {"entry_lo": 99.0, "entry_hi": 101.0, "shares": 4, "total_cost": 400.0, "stop": 94.0,
                    "port_pct": 4.0, "portfolio_value": 10000.0}}
    e.update(over)
    return e


def test_18_a_buy_card_with_a_legacy_warning_is_ready_to_enter_green_and_prints_the_summary_fold():
    h = notify._watchlist_card_html(_email_buy(deterioration_warning="LEGACY-CAUTION-TEXT"), None, None,
                                    built_at="2026-12-28T09:45:00")
    assert "✅ READY TO ENTER" in h and "#22c55e" in h
    assert "WITH CAUTION" not in h and "#f59e0b" not in h and "LEGACY-CAUTION-TEXT" not in h
    assert "its own chart is 8.0% below" in h
    assert "&lt;b&gt;" in h and "<b>" not in h                         # the summary is escaped


def test_19_a_non_buy_card_with_a_legacy_chart_only_string_never_prints_it():
    e = _email_buy(deterioration_chart_only="LEGACY-CHART-ONLY", deterioration_warning="LEGACY-WARN")
    e.pop("sizing")                                                   # no order line: not a buy
    h = notify._watchlist_card_html(e, None, None, slot_time="9:45 AM")
    assert "READY TO ENTER" not in h
    assert "LEGACY-CHART-ONLY" not in h and "LEGACY-WARN" not in h and "own chart" not in h


# ═══ the mirror (item 7, relay) ═════════════════════════════════════════════════════════════════
def test_card_text_relays_the_buy_summary_and_an_empty_lens_as_none():
    c = _card(92.0)
    view = {"kind": wm.KIND_BUY, "badge": "Buy", "line": "x", "tone": "green", "shares": 4}
    t = wm.card_text(view, c)
    assert t["summary"] == c["summary"] and t["institutional_lens"] is None
    assert "deterioration_warning" not in t


# ═══ source pins (items 20, 21) ═════════════════════════════════════════════════════════════════
_RETIRED = ("the composite still rates it", "WITH CAUTION", "candidate_deterioration_caption",
            "candidate_deterioration_flag", "entry_tier(", "candidate_flag")


def _py_sources(*roots):
    for r in roots:
        p = ROOT / r
        yield from ([p] if p.is_file() else sorted(p.rglob("*.py")))


def test_21_no_engine_module_carries_the_retired_caption_or_its_helpers():
    hits = []
    for f in _py_sources("stock_analyzer", "cron_runner.py"):
        src = f.read_text(encoding="utf-8")
        for bad in _RETIRED:
            if bad in src:
                hits.append((f.name, bad))
    assert hits == []


def test_the_deleted_helpers_are_gone():
    from stock_analyzer import exit_advisor, trade_economics
    assert not hasattr(exit_advisor, "candidate_deterioration_flag")
    assert not hasattr(exit_advisor, "candidate_deterioration_caption")
    assert not hasattr(exit_advisor, "_CANDIDATE_TIER_PHRASE")
    assert not hasattr(trade_economics, "entry_tier")
    assert not hasattr(och, "candidate_flag")


def test_the_card_key_stays_always_none_on_every_advisor_action():
    for price in (85.0, 92.0, 100.0):
        assert _card(price)["deterioration_warning"] is None


def test_app_has_no_caption_render_of_the_retired_keys():
    """EXPECTED TO FAIL until the lead lands C6's app.py hunks (S9, S12, S21)."""
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "deterioration_warning" not in app
    assert "deterioration_chart_only" not in app


def test_app_user_guide_and_source_carry_no_retired_wording():
    """EXPECTED TO FAIL until the lead lands C6's app.py hunks (S20, the User Guide paragraph)."""
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    for bad in ("the composite still rates it", "WITH CAUTION", "candidate_deterioration"):
        assert bad not in app, bad
    assert re.search(r"short of the EXIT line that would hold it", app)

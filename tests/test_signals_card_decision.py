"""A4 C3a-ii (docs/plans/tuneup-sell.md, planner C3a-ii spec; owner Q3 / Q4 2026-12-22):
📡 Signals relays 🏠 Act Today's decision instead of sizing its own sale.

* `portfolio.rebalance_actions` fires the standing trim card on the SHARED rule
  (`concentration_trim`: above `SINGLE_NAME_TRIM_TRIGGER`, no gain condition) and words it
  "Over the Single-Name Trim Trigger"; the earnings-week leg is unchanged.
* `rebal_trim` history keeps its pre-existing meaning (weight above the trigger AND a gain
  above `REBALANCE_TRIM_PNL_PCT`): a no-gain card writes no row (DoD #8).
* `signals_card_decision.decide(act, cover, ...)` states one decision per trim / review card
  (no share count, no dollar figure, no "Sell N shares") and gives the "📒 Sell per Act Today"
  button only when Act Today's cover sells the name, with the cover's shares.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pandas as pd
import pytest

from stock_analyzer import rec_events_capture as rec
from stock_analyzer import signals_card_decision as scd
from stock_analyzer.constants import (
    REBALANCE_TRIM_PNL_PCT,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
)
from stock_analyzer.portfolio import rebalance_actions

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parents[1]


# ── fixtures ─────────────────────────────────────────────────────────────────

def _book(weight, pnl, *, shares=100, signal="Hold", n_others=9):
    """One AAA row at `weight` / `pnl`, plus small filler names (weights are not normalised:
    rebalance_actions reads `Weight (%)` as given)."""
    rows = [{
        "Ticker": "AAA", "Weight (%)": weight, "P&L (%)": pnl, "Price": 100.0,
        "Shares": shares, "Signal": signal, "Score": 60.0, "Stop": 90.0,
        "Gap to Stop (%)": 10.0, "Market Value": shares * 100.0, "Avg Cost": 100.0,
        "Stop Type": "ATR Stop", "Sector": "Tech",
    }]
    for i in range(n_others):
        rows.append({
            "Ticker": f"F{i}", "Weight (%)": 2.0, "P&L (%)": 1.0, "Price": 10.0,
            "Shares": 10, "Signal": "Hold", "Score": 60.0, "Stop": 9.0,
            "Gap to Stop (%)": 10.0, "Market Value": 100.0, "Avg Cost": 10.0,
            "Stop Type": "ATR Stop", "Sector": "Tech",
        })
    return pd.DataFrame(rows)


def _trim(df, **kw):
    return next((a for a in rebalance_actions(df, **kw)
                 if a["type"] == "trim" and a["ticker"] == "AAA"), None)


# ── rebalance_actions: the shared rule, no gain condition ────────────────────

def test_trim_card_fires_above_trigger_with_a_small_gain():
    w = SINGLE_NAME_TRIM_TRIGGER + 0.1
    a = _trim(_book(w, REBALANCE_TRIM_PNL_PCT - 1.0))
    assert a is not None
    assert a["basis"] == "ceiling"
    assert a["title"] == "Over the Single-Name Trim Trigger"
    assert a["trigger"] == (f"Weight {w:.1f}% is over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% "
                            f"single-name trim trigger")
    assert a["target_weight"] == SINGLE_NAME_CEILING


def test_trim_card_fires_on_a_loss_too():
    assert _trim(_book(SINGLE_NAME_TRIM_TRIGGER + 2.0, -12.0)) is not None


def test_trim_card_not_at_the_trigger_itself():
    assert _trim(_book(SINGLE_NAME_TRIM_TRIGGER, REBALANCE_TRIM_PNL_PCT + 20.0)) is None


def test_trim_card_carries_the_holding_count():
    a = _trim(_book(SINGLE_NAME_TRIM_TRIGGER + 1.0, 5.0, n_others=9))
    assert a["n_positions"] == 10


def test_earnings_week_leg_unchanged():
    a = _trim(_book(19.0, -5.0, n_others=14), earnings_days={"AAA": 3})
    assert a is not None and a["basis"] == "earnings_week" and a["earnings_days"] == 3
    assert "earnings in 3d" in a["trigger"]


def test_old_gain_title_is_gone():
    src = (ROOT / "stock_analyzer" / "portfolio.py").read_text(encoding="utf-8")
    assert "Oversized Position with Strong Gain" not in src


# ── rebal_trim history keeps its meaning (DoD #8) ────────────────────────────

def test_no_gain_trim_card_writes_no_rebal_trim_row():
    df = _book(19.0, REBALANCE_TRIM_PNL_PCT - 1.0)
    assert _trim(df) is not None            # the card now fires...
    assert rec._build_rebal_trim_rows(df, "2026-12-22") == []   # ...but no history row


def test_gain_trim_card_still_writes_its_rebal_trim_row():
    df = _book(19.0, REBALANCE_TRIM_PNL_PCT + 10.0)
    rows = rec._build_rebal_trim_rows(df, "2026-12-22")
    assert [r["ticker"] for r in rows] == ["AAA"]


# ── signals_card_decision.decide ─────────────────────────────────────────────

def _act(kind="trim", *, weight=19.0, shares=100, earnings_days=None, n=10, ticker="AAA"):
    return {"type": kind, "ticker": ticker, "weight": weight, "shares": shares,
            "earnings_days": earnings_days, "n_positions": n, "price": 100.0}


_NO_SIZE = re.compile(r"\$|\*\*|\b\d+ shares?\b|Sell \d")


def _clean(text):
    assert isinstance(text, str) and text
    assert not _NO_SIZE.search(text), text


def test_add_card_has_no_sell_decision():
    assert scd.decide(_act("add"), {}) is None


def test_trim_relays_act_today_sale_with_its_shares():
    d = scd.decide(_act(), {"AAA": {"exit": False, "shares": 7}})
    assert d["text"] == "No separate trim: today's sale of AAA is the one on 🏠 Act Today."
    assert d["sell_button"] == {"show": True, "shares": 7}
    assert d["refresh"] is False
    _clean(d["text"])


def test_trim_due_but_act_today_has_none_fails_closed():
    d = scd.decide(_act(), {})
    assert "🏠 Act Today has no trim of it" in d["text"]
    assert d["refresh"] is True
    assert d["sell_button"]["show"] is False
    _clean(d["text"])


def test_trim_cover_unbuilt_is_no_decision_and_no_button():
    d = scd.decide(_act(), None)
    assert d["text"].startswith("No single-name decision today: 🏠 Act Today couldn't be built")
    assert d["sell_button"]["show"] is False


def test_trim_subshare_is_no_trim_and_no_button():
    # 18.5% of a 1-share holding: the excess over 15% is under one share.
    d = scd.decide(_act(weight=18.5, shares=1), {})
    assert d["text"].startswith("No trim today: AAA is over the")
    assert d["sell_button"]["show"] is False


def test_trim_hold_line_kept():
    d = scd.decide(_act(), {"AAA": {"exit": False, "shares": 7}})
    assert d["hold_line"] == ("Adds held: 📈 Grow Today adds nothing to AAA while it is at or "
                              f"above {SINGLE_NAME_CEILING:.0f}%.")


def test_review_not_sold_today():
    d = scd.decide(_act("review"), {})
    assert d["text"] == "No sell today — Act Today doesn't sell AAA."
    assert d["sell_button"]["show"] is False
    assert d["hold_line"] is None


def test_review_cover_unbuilt():
    d = scd.decide(_act("review"), None)
    assert d["text"] == "No sell decision — the sell check couldn't run."
    assert d["sell_button"]["show"] is False


def test_review_exit_uses_the_whole_holding():
    d = scd.decide(_act("review", shares=12), {"AAA": {"exit": True, "shares": None}})
    assert d["text"] == "Sell today: 🏠 Act Today exits AAA."
    assert d["sell_button"] == {"show": True, "shares": 12}


def test_review_risk_off_and_sale_texts():
    d = scd.decide(_act("review"), {"AAA": {"exit": False, "shares": None, "risk_off": True}})
    assert d["text"] == "Sell today: 🏠 Act Today's risk-off trim of AAA."
    assert d["sell_button"] == {"show": True, "shares": None}
    d = scd.decide(_act("review"), {"AAA": {"exit": False, "shares": 3}})
    assert d["text"] == "Sell today: the sale of AAA on 🏠 Act Today."
    assert d["sell_button"] == {"show": True, "shares": 3}


@pytest.mark.parametrize("kind", ["trim", "review"])
def test_unread_read_offers_refresh_and_no_button(kind):
    d = scd.decide(_act(kind), {"AAA": {"exit": False, "shares": 7}}, unread=True)
    assert d["refresh"] is True
    assert d["sell_button"]["show"] is False
    assert "🔄 Refresh from Home" in d["text"]


def test_lower_case_ticker_matches_cover():
    d = scd.decide(_act("review", ticker="aaa"), {"AAA": {"exit": False, "shares": 3}})
    assert d["sell_button"] == {"show": True, "shares": 3}


@pytest.mark.parametrize("bad", [None, "x", 3, {"type": "trim"}, {"type": "review"},
                                 {"type": "trim", "ticker": None}])
def test_never_raises_on_bad_input(bad):
    d = scd.decide(bad, {})
    assert d is None or (isinstance(d["text"], str) and d["text"]
                         and d["sell_button"]["show"] is False)


# ── app.py wiring (📡 Signals) ───────────────────────────────────────────────

def _signals_block():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    start = src.index('st.subheader("💡 Signal-Driven Actions")')
    end = src.index('with _sa_tab2:', start)
    return src, src[start:end]


def test_signals_block_relays_the_decision():
    _src, blk = _signals_block()
    assert "signals_card_decision.decide_read(" in blk
    assert "_render_sell_per_act_today(" in blk
    assert "Today's decision" in blk


def test_signals_block_sizes_no_sale_of_its_own():
    _src, blk = _signals_block()
    for gone in ("Recommended Action", "half_shares", "Log trade for", "_tj_prefill",
                 "REBAL_TRIM", "Option B", "earnings_note", "standing_line(",
                 "prefill_note(", "signals_card_line("):
        assert gone not in blk, gone


def test_signals_disclaimers_deleted():
    src, _blk = _signals_block()
    assert "so you decide, not an algorithm" not in src
    assert "not personal financial advice" not in src


def test_module_is_pure():
    tree = ast.parse((ROOT / "stock_analyzer" / "signals_card_decision.py")
                     .read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    assert not mods & {"streamlit", "requests", "datetime"}


# ── A4 C3a-ii fix round (Opus review FIX-FIRST): B1 / N2 / B2 / B3 / N1 / N3 ──────────────────

def test_review_conditional_report_day_trim_is_no_sell_yet():
    d = scd.decide(_act("review"), {}, conditional=frozenset({"AAA"}))
    assert d["text"] == ("No sell yet: 🏠 Act Today's trim of AAA applies only if the company "
                         "hasn't reported yet.")
    assert (d["state"], d["reason"]) == ("conditional", "conditional")
    assert d["hold_line"] is None and d["refresh"] is False
    assert d["sell_button"] == {"show": False, "shares": None}


def test_review_watch_close_is_no_sell_yet():
    d = scd.decide(_act("review"), {}, watch_close=frozenset({"AAA"}))
    assert d["text"] == "No sell yet: 🏠 Act Today exits AAA only if it closes below its stop."
    assert (d["state"], d["reason"]) == ("conditional", "watch_close")
    assert d["hold_line"] is None and d["refresh"] is False
    assert d["sell_button"] == {"show": False, "shares": None}


def test_trim_watch_close_is_no_sell_yet():
    d = scd.decide(_act("trim"), {}, watch_close=frozenset({"AAA"}))
    assert d["text"] == "No sell yet: 🏠 Act Today exits AAA only if it closes below its stop."
    assert (d["state"], d["reason"]) == ("conditional", "watch_close")
    assert d["hold_line"] is None
    assert d["sell_button"] == {"show": False, "shares": None}


def test_trim_and_review_cards_agree_on_a_conditional_report_day_trim():
    cond = frozenset({"AAA"})
    t = scd.decide(_act("trim"), {}, conditional=cond)
    r = scd.decide(_act("review"), {}, conditional=cond)
    for d in (t, r):
        assert "applies only if the company hasn't reported yet" in d["text"]
        assert "doesn't sell" not in d["text"]
        assert d["sell_button"]["show"] is False


def test_a_definite_sale_beats_a_conditional_or_watch_close_mention():
    d = scd.decide(_act("review"), {"AAA": {"exit": False, "shares": 3}},
                   conditional=frozenset({"AAA"}), watch_close=frozenset({"AAA"}))
    assert d["text"] == "Sell today: the sale of AAA on 🏠 Act Today."
    d = scd.decide(_act("trim"), {"AAA": {"exit": False, "shares": 3}},
                   watch_close=frozenset({"AAA"}))
    assert d["reason"] == "sale"


@pytest.mark.parametrize("bad", [None, "AAA", 5, {"AAA": 1}])
def test_garbage_watch_close_makes_no_claim(bad):
    d = scd.decide(_act("review"), {}, watch_close=bad)
    assert d["text"] == "No sell today — Act Today doesn't sell AAA."
    d = scd.decide(_act("trim"), {"AAA": {"exit": False, "shares": 7}}, watch_close=bad)
    assert d["reason"] == "sale"


def test_unread_beats_watch_close_and_conditional():
    d = scd.decide(_act("review"), {}, watch_close=frozenset({"AAA"}),
                   conditional=frozenset({"AAA"}), unread=True)
    assert d["refresh"] is True and d["reason"] == "stale"


def test_button_comes_from_the_same_cover_entry_as_the_text():
    # a lower-case cover key: the text finds the entry (case-insensitive), so the button must too
    d = scd.decide(_act("review", shares=12), {"aaa": {"exit": True, "shares": None}})
    assert d["text"] == "Sell today: 🏠 Act Today exits AAA."
    assert d["sell_button"] == {"show": True, "shares": 12}


def test_driver_texts_carry_no_advice():
    from stock_analyzer.signal_driver import DRIVER_TEXT
    for k, txt in DRIVER_TEXT.items():
        low = txt.lower()
        assert "urgency" not in low and "stop may handle" not in low, k
        assert "before acting" not in low, k


def test_report_day_signals_text_has_no_advice_tail():
    src = (ROOT / "stock_analyzer" / "report_day.py").read_text(encoding="utf-8")
    assert "Weigh it before acting" not in src


def test_signals_block_carries_no_advice_beside_the_decision():
    _src, blk = _signals_block()
    for gone in ("act with more urgency", "stop may handle", "Fundamentals back the hold",
                 "weakens the case for holding", "Weigh it before acting"):
        assert gone not in blk, gone


def test_header_states_no_urgency_for_a_trim_or_review_card():
    _src, blk = _signals_block()
    i = blk.index("with st.expander(")
    pre = blk[:i]
    assert "_sg_dec = signals_card_decision.decide_read(" in pre     # decided BEFORE the expander
    assert blk.count("signals_card_decision.decide_read(") == 1       # and not twice
    exp = blk[i:blk.index("):", i)]
    assert "expanded=_sg_open" in exp
    # _sg_open reads the decision for a trim / review card and keeps the add card's own rule
    assert '_sg_dec["state"] in ("act_sells", "conditional") or _sg_dec["refresh"]' in pre
    assert '_sg_open = (urgency == "high")' in pre
    # the badge is not appended unconditionally to every header any more
    assert "{act['title']}  ·  {urgency_badge}" not in exp
    assert "{act['title']}{_sg_badge}" in exp


def test_refresh_button_is_per_card_not_page_wide():
    _src, blk = _signals_block()
    assert "_sa_refresh_drawn" not in blk
    assert "_render_stale_refresh(f\"sa_sg_unread_{ticker}_{act['type']}\")" in blk


def test_signals_page_reads_act_today_once_and_passes_watch_close():
    src, blk = _signals_block()
    i = src.index('elif page == "📡 Signals & Advice":')
    page = src[i:src.index('elif page == "🔗 Risk Analysis":', i)]
    assert page.count("_verified_act_today_read()") == 1
    assert "_verified_act_today_sells()" not in page
    assert '_sa_sells = _sa_page["sells"]' in page
    assert page.index("_sa_read = _verified_act_today_read()") < page.index("if _sa_offline:")
    # A6 C5: the card decision is made over the page's one read; the watch-the-close names are
    # derived in `stale_withhold.relay_input` and handed to `decide` by `decide_read`
    assert "signals_card_decision.decide_read(act, _sa_read)" in blk
    _sw = (ROOT / "stock_analyzer" / "stale_withhold.py").read_text(encoding="utf-8")
    _scd = (ROOT / "stock_analyzer" / "signals_card_decision.py").read_text(encoding="utf-8")
    assert "conditional_exit.conditional_tickers(active)" in _sw
    assert 'watch_close=ri["watch_close"]' in _scd

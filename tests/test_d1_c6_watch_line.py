"""D1 C6 chunk 1 (spec c:/tmp/planner_1230/d1_c6_spec.md section 2.1 and 3.1 items 1-6): the D2 WATCH
clause, `own_chart_hold.watch_line`, the `watch` key on `result_from`'s passed note, and the
`entry_check` copy tuple.

A WATCH read is a clear (not a hold): a drop of at least DETERIORATION_WATCH_DD_PCT from the 3-month
high, under the 50-day average, short of the EXIT line. The clause is plain text for the buy's own
reason; it exists only while the hold is live and the read is a WATCH clear.

No network, no DB, no live clock.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import entry_eligibility as ee
from stock_analyzer import exit_advisor as xa
from stock_analyzer import own_chart_hold as och

pytestmark = pytest.mark.fast

AS_OF = date(2026, 12, 28)          # a Monday; the last completed bar is Thu 12-24
FLAT = {"tone": "flat", "sp500_pct": -0.1, "available": True, "source": "live", "as_of": None}
CLEAR_MAP = {"sectors": set(), "reasons": {}}
GOOD_NEWS = {"compound": 0.1, "n": 3, "headline": "fine"}

EXACT_8_2 = ("its own chart is 8.2% below its 3-month high and under its 50-day average, "
             "short of the EXIT line that would hold it")


def _frame(closes, end="2026-12-24", hi=0.5, lo=0.5):
    idx = pd.bdate_range(end=end, periods=len(closes))
    c = pd.Series(list(closes), index=idx, dtype=float)
    return pd.DataFrame({"Open": c, "High": c + hi, "Low": c - lo, "Close": c})


def _stats(sma=95.0, peak=100.0, atr=1.0, **kw):
    s = {"state": "ok", "why": None, "sma": sma, "peak": peak, "peak_session": "2026-10-01",
         "atr": atr, "below_ma_count": 3, "n_bars": 70, "as_of": "2026-12-28"}
    s.update(kw)
    return s


def _bundle(price, closes=None, asset_type=None):
    b = {"df": _frame(closes if closes is not None else [100.0] * 70), "current_price": price}
    if asset_type is not None:
        b["asset_type"] = asset_type
    return b


def _check(bundle, **kw):
    base = dict(bundle=bundle, as_of=AS_OF, tone_state=FLAT, macro_map=CLEAR_MAP, news=GOOD_NEWS,
                gate_ids={"deterioration": "G-42"})
    base.update(kw)
    return ee.entry_check(**base)


def _is_watch_clear(d):
    return d["state"] == "clear" and d["tier"] == xa.WATCH


# 1. the exact text
def test_exact_text_for_an_8_2_percent_drop_under_the_average():
    d = och.decide(_stats(sma=95.0, peak=100.0, atr=1.0), 91.80)
    assert d["state"] == "clear" and d["tier"] == xa.WATCH and math.isclose(d["exit_floor"], 12.0)
    assert och.watch_line(d) == EXACT_8_2
    assert och.watch_line(d, "XYZ") == EXACT_8_2          # the ticker is accepted and unused


# 2. the boundary invariant over a whole-cent grid
@pytest.mark.parametrize("atr", [1.0, None])
def test_line_exists_exactly_on_a_live_watch_clear_over_the_grid(atr):
    s = _stats(sma=95.0, peak=100.0, atr=atr)
    n_line = 0
    for cents in range(7500, 10001):
        px = cents / 100
        d = och.decide(s, px)
        w = och.watch_line(d)
        want = _is_watch_clear(d) and C.ENTRY_DETERIORATION_HOLD_TIER == "EXIT"
        assert (w is not None) == want, (px, d["state"], d["tier"])
        n_line += w is not None
    assert n_line > 0


def test_drop_exactly_at_the_watch_threshold_is_a_line_and_a_hair_less_is_not():
    s = _stats(sma=95.0, peak=100.0, atr=1.0)
    assert C.DETERIORATION_WATCH_DD_PCT == 6.0
    assert och.watch_line(och.decide(s, 94.00)) is not None          # dd exactly 6.0, under the average
    assert och.watch_line(och.decide(s, 94.01)) is None              # dd 5.99


def test_price_equal_to_the_average_with_an_8_percent_drop_is_none():
    s = _stats(sma=92.0, peak=100.0, atr=1.0)
    assert och.decide(s, 92.00)["tier"] is None
    assert och.watch_line(och.decide(s, 92.00)) is None
    assert och.watch_line(och.decide(s, 91.99)) is not None


def test_the_holds_edge_exit_line_clears_first():
    s = _stats(sma=95.0, peak=100.0, atr=1.0)
    hold = och.decide(s, 88.00)
    assert hold["state"] == "hold" and och.watch_line(hold) is None
    cp = hold["clear_price"]
    assert cp == 88.01
    assert och.watch_line(och.decide(s, round(cp - 0.01, 2))) is None   # a hold
    assert och.watch_line(och.decide(s, cp)) is not None                # the line clears first


def test_the_holds_edge_average_clears_first_is_none():
    s = _stats(sma=88.0, peak=100.0, atr=1.0)
    hold = och.decide(s, 87.99)
    assert hold["state"] == "hold" and och.watch_line(hold) is None
    cp = hold["clear_price"]
    assert cp == 88.00
    d = och.decide(s, cp)
    assert d["state"] == "clear" and d["tier"] is None
    assert och.watch_line(d) is None


def test_atr_unknown_eight_percent_under_the_average_is_a_line_and_deep_is_none():
    s = _stats(sma=95.0, peak=100.0, atr=None)
    assert och.watch_line(och.decide(s, 92.00)) is not None            # dd 8, floor 12.0
    for px in (88.0, 86.0, 84.0, 81.0):                               # 12-19% under the high, under the average
        d = och.decide(s, px)
        assert d["state"] == "unread" and d["why"] == "no_atr"
        assert och.watch_line(d) is None
    assert och.watch_line(och.decide(s, 79.0)) is None                 # past the ceiling: a hold


def test_young_unread_no_price_junk_and_none_never_raise_and_say_nothing():
    young = {"state": "young", "why": None, "sma": None, "peak": None, "peak_session": None,
             "atr": None, "below_ma_count": None, "n_bars": 30, "as_of": "2026-12-28"}
    unread = {"state": "unread", "why": "no_history", "sma": None, "peak": None,
              "peak_session": None, "atr": None, "below_ma_count": None, "n_bars": 0, "as_of": None}
    for d in (och.decide(young, 90.0), och.decide(unread, 90.0), och.decide(_stats(), None),
              och.decide(_stats(), float("nan")), och.decide(None, 90.0)):
        assert och.watch_line(d) is None
    assert och.decide(_stats(), None)["why"] == "no_price"
    for junk in (None, {}, [], "x", 3, {"state": "clear"}, {"state": "clear", "tier": xa.WATCH},
                 {"state": "clear", "tier": xa.WATCH, "dd_pct": "x", "price": 90.0, "sma": 95.0},
                 {"state": "clear", "tier": xa.WATCH, "dd_pct": float("nan"), "price": 90.0, "sma": 95.0},
                 {"state": "clear", "tier": xa.WATCH, "dd_pct": 8.0, "price": None, "sma": 95.0},
                 {"state": "clear", "tier": xa.WATCH, "dd_pct": 8.0, "price": 96.0, "sma": 95.0},   # not under
                 {"state": "clear", "tier": xa.WATCH, "dd_pct": 8.0, "price": 90.0, "sma": 0.0},
                 {"state": "clear", "tier": xa.WATCH, "dd_pct": True, "price": 90.0, "sma": 95.0}):
        assert och.watch_line(junk) is None


def test_an_exit_tier_clear_or_a_trim_tier_is_never_a_line():
    base = {"state": "clear", "dd_pct": 8.0, "price": 90.0, "sma": 95.0}
    for tier in (None, xa.EXIT, xa.TRIM):
        assert och.watch_line(dict(base, tier=tier)) is None
    assert och.watch_line(dict(base, tier=xa.WATCH, state="hold")) is None
    assert och.watch_line(dict(base, tier=xa.WATCH)) is not None


# 3. retired
def test_a_retired_hold_gives_no_line_and_no_note(monkeypatch):
    s = _stats(sma=95.0, peak=100.0, atr=1.0)
    watch_d, exit_d = och.decide(s, 91.80), och.decide(s, 85.00)
    monkeypatch.setattr(C, "ENTRY_DETERIORATION_HOLD_TIER", None)
    assert och.watch_line(watch_d) is None
    assert och.watch_line(exit_d) is None
    assert och.result_from(s, 91.80) is None
    assert och.result_from(s, 85.00) is None


# 4. result_from
def test_result_from_carries_watch_exactly_when_the_line_exists_and_detail_is_unchanged():
    s = _stats(sma=95.0, peak=100.0, atr=1.0)
    n_note = 0
    for cents in range(7500, 10001, 7):
        px = cents / 100
        note = och.result_from(s, px)
        d = och.decide(s, px)
        if note["kind"] != "passed":
            assert d["state"] == "hold"
            continue
        w = och.watch_line(d)
        assert ("watch" in note) == (w is not None), px
        if w is not None:
            assert note["watch"] == w
            n_note += 1
        assert set(note) - {"watch"} == {"kind", "check", "detail"}
    assert n_note > 0
    note = och.result_from(s, 91.80)
    assert note["detail"] == "8.2% below its 3-month high, under the 12.0% EXIT line"
    assert note["watch"] == EXACT_8_2
    assert "watch" not in och.result_from(s, 96.0)                       # at or above the average


def test_the_young_note_never_carries_watch():
    young = {"state": "young", "why": None, "sma": None, "peak": None, "peak_session": None,
             "atr": None, "below_ma_count": None, "n_bars": 30, "as_of": "2026-12-28"}
    note = och.result_from(young, 90.0)
    assert note["young"] is True and "watch" not in note


def test_an_etf_watch_note_carries_the_clause():
    s = _stats(sma=95.0, peak=100.0, atr=1.0)
    note = och.result_from(s, 91.80, asset_type="etf")
    assert note["kind"] == "passed" and note["watch"] == EXACT_8_2


def test_entry_result_carries_watch_on_a_bundle_read():
    note = och.entry_result(_bundle(92.0), AS_OF)
    assert note["kind"] == "passed" and isinstance(note["watch"], str)
    assert och.entry_result(_bundle(100.0), AS_OF).get("watch") is None


# 5. the entry_check copy tuple
def test_entry_check_copies_watch_into_passed():
    res = _check(_bundle(92.0))
    note = next(p for p in res["passed"] if p["check"] == "deterioration")
    assert res["eligible"] is True
    assert note["watch"] == och.watch_line(och.decide(och.read(_bundle(92.0)["df"], AS_OF), 92.0))
    clean = _check(_bundle(100.0))
    note = next(p for p in clean["passed"] if p["check"] == "deterioration")
    assert "watch" not in note


# 6. no output contains a forbidden string
def test_no_output_over_the_grid_carries_markup_or_the_retired_wording():
    bad = ("**", "$", "rates it", "WITH CAUTION", "Execute the plan", "<", ">", "&")
    seen = 0
    for atr in (1.0, None):
        s = _stats(sma=95.0, peak=100.0, atr=atr)
        for cents in range(7500, 10001, 3):
            w = och.watch_line(och.decide(s, cents / 100))
            note = och.result_from(s, cents / 100)
            for txt in (w, (note or {}).get("watch"), (note or {}).get("detail")):
                if txt:
                    seen += 1
                    assert not any(b in txt for b in bad), txt
                    assert txt == txt.strip() and not txt.endswith(".")
    assert seen > 0


def test_watch_line_exists_and_candidate_flag_is_gone():
    assert hasattr(och, "watch_line") and not hasattr(och, "candidate_flag")

def test_the_printed_drop_never_equals_a_line_it_is_under():
    # D1 C6 Opus review: a plain {dd:.1f} rounded 11.96 up to "12.0" under a 12.0 line;
    # the clause floors to the tenth, so the printed drop stays under the floor (the module's rule).
    import re
    for px in (88.04, 88.05, 88.20, 90.01, 93.99):
        d = och.decide(_stats(sma=95.0, peak=100.0, atr=1.0), px)
        line = och.watch_line(d)
        if line is None:
            continue
        shown = float(re.search(r"is ([0-9.]+)% below", line).group(1))
        assert shown <= d["dd_pct"] + 1e-9, (px, line)
        assert shown < d["exit_floor"], (px, line)
    assert och.watch_line(och.decide(_stats(sma=95.0, peak=100.0, atr=1.0), 88.04)).startswith(
        "its own chart is 11.9% below")

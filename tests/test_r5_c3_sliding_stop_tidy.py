"""R5 C3 SlidingStopTidy (docs/plans/r5-held-stops-splits.md "C3"; register row SlidingStopTidy).

Items 1, 2, 3, 5, 6, 7, 8, 9 (item 4 is C5, item 10 is C6). Pure wording / robustness
changes: no stop value, no gate and no signature moves. No network, no DB, no app import."""
from __future__ import annotations

import inspect
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import held_stop_carry as hc
from stock_analyzer import held_stop_floor as hf
from stock_analyzer import held_stop_view as hv
from stock_analyzer import held_stop_wiring as hw
from stock_analyzer import portfolio as pf
from stock_analyzer import stop_basis_notice as sbn
from tests.test_held_stop_carry import AVG
from tests.test_held_stop_carry_wiring import HOLD, _scenarios, build, falling, mrow
from tests.test_held_stop_floor import Scenario, T
from tests.test_held_stop_floor_wiring import _fallback, _port, saved, s  # noqa: F401  (fixtures)
from tests.test_stop_basis_notice import MISMATCH_REASON, _md, full, res



@pytest.fixture(autouse=True)
def early_trail(monkeypatch):
    monkeypatch.setattr(C, "HELD_TRAIL_START", "2025-01-01")


# ── item 1: "now on its full-history basis" ─────────────────────────────────
def test_item1_the_u3_note_does_not_claim_the_journal_was_fixed():
    held = {"C": full(90.0)}
    md = _md(held)
    lines = md.split("\n")
    assert lines[0] == "ℹ️ **Stop basis: a stop is now on its full-history basis.**"
    assert lines[-1] == ("- **C**: its stop is now on its full-history basis at \\$90.00, below "
                         "the carried \\$95.00 from 2026-11-20; the full-history figure is lower, "
                         "so the carried stop no longer applies.")
    em = sbn.email_lines(sbn.rows(held), sbn.drop_rows(held))
    assert em == ["C: its stop is now on its full-history basis at $90.00, below the carried "
                  "$95.00 from 2026-11-20; the full-history figure is lower, so the carried "
                  "stop no longer applies."]
    assert "back on your full trade history" not in md


# ── item 2: avg_cost into carry_row_seen; drop_rows skips a changed average cost ──
def _seen_full(res_stop=90.0, avg=50.0, seen_avg=100.0):
    r = full(res_stop)
    r["avg_cost"] = avg
    if seen_avg is not None:
        r["carry_row_seen"]["avg_cost"] = seen_avg
    return r


def test_item2_drop_rows_skips_a_row_saved_at_a_different_average_cost():
    # a 2:1 split during the carried spell: the saved stop is pre-split, today's is post-split
    assert sbn.drop_rows({"A": _seen_full(avg=50.0, seen_avg=100.0)}) == []
    got = sbn.drop_rows({"A": _seen_full(avg=100.0, seen_avg=100.0)})
    assert [d["ticker"] for d in got] == ["A"]
    # equal at the cent still emits (the same rounding the carry's own check uses)
    assert [d["ticker"] for d in sbn.drop_rows({"A": _seen_full(avg=100.004, seen_avg=100.0)})] == ["A"]
    assert sbn.drop_rows({"A": _seen_full(avg=100.02, seen_avg=100.0)}) == []


def test_item2_a_missing_average_cost_on_either_side_is_unknown_not_a_skip():
    assert len(sbn.drop_rows({"A": _seen_full(avg=50.0, seen_avg=None)})) == 1     # an old row
    no_cur = _seen_full(avg=50.0, seen_avg=100.0)
    del no_cur["avg_cost"]
    assert len(sbn.drop_rows({"A": no_cur})) == 1
    for junk in (float("nan"), "x", None):
        assert len(sbn.drop_rows({"A": _seen_full(avg=50.0, seen_avg=junk)})) == 1
        assert len(sbn.drop_rows({"A": _seen_full(avg=junk, seen_avg=100.0)})) == 1


def test_item2_carry_row_seen_copies_avg_cost_and_changes_nothing_else():
    days, _, fall = falling()
    i = 60
    raw = build(fall, days[i], {})
    row = mrow(fall, days, i, round(raw["stop"] + 5.0, 2))
    eff = build(fall, days[i], {T: row})
    assert eff["carry_row_seen"] == {"stop": row["stop"], "source_basis": row["source_basis"],
                                     "as_of": row["as_of"], "stop_set_on": row["stop_set_on"],
                                     "avg_cost": AVG}
    assert eff["stop"] == row["stop"] and eff["carry"]["state"] == hc.APPLIED
    # an old saved row without avg_cost still reads: unknown (None), and the stop is untouched
    old = {k: v for k, v in row.items() if k != "avg_cost"}
    got = build(fall, days[i], {T: old})
    assert got["carry_row_seen"]["avg_cost"] is None
    assert got["carry"]["state"] == hc.LAPSED and got["stop"] == raw["stop"]    # incomplete row, as before


def test_item2_no_signature_moved():
    assert hc.CARRY_SIG_VERSION == "v1" and hc.carry_sig() == "carry-v1"
    assert hf.POLICY_SIG_VERSION == "v1"
    assert inspect.getsource(hc).count("CARRY_SIG_VERSION = ") == 1


def test_item2_a_real_full_result_with_a_changed_average_cost_gives_no_drop():
    s_ = Scenario()
    run = _scenarios(s_)["full"]
    seen = {"stop": 9999.0, "source_basis": "prior_session", "as_of": s_.days[117].isoformat(),
            "stop_set_on": s_.days[110].isoformat()}
    same = run({T: dict(seen, avg_cost=s_.avg)})
    assert same["carry_row_seen"]["avg_cost"] == s_.avg and len(sbn.drop_rows({T: same})) == 1
    split = run({T: dict(seen, avg_cost=s_.avg * 2)})
    assert sbn.drop_rows({T: split}) == []
    assert split["stop"] == same["stop"]                       # never moves a stop


# ── item 3: unreadable-only set ──────────────────────────────────────────────
UNREAD = dict(status="unreadable", reason="trade journal could not be read")


def test_item3_unreadable_only_warning_has_its_own_header():
    md = _md({"C": res(state=hc.APPLIED, value=101.5, set_on="2026-11-20", **UNREAD)})
    assert md.split("\n")[0] == ("⚠️ **Stop basis: C is on a carried stop while the trade journal "
                                 "can't be read.**")
    md2 = _md({"C": res(state=hc.APPLIED, value=1.0, set_on="2026-11-20", **UNREAD),
               "D": res(state=hc.NOT_BINDING, value=2.0, set_on="2026-11-20", **UNREAD)})
    assert md2.split("\n")[0] == ("⚠️ **Stop basis: C and D are on carried stops while the trade "
                                  "journal can't be read.**")
    assert "until the trade journal is fixed" not in md and "is fixed" not in md2


def test_item3_unreadable_rows_never_say_your_trades_dont_change():
    for state, value in ((hc.APPLIED, 101.5), (hc.NOT_BINDING, 90.0), (hc.APPLIED, None)):
        md = _md({"C": res(state=state, value=value, set_on="2026-11-20", **UNREAD)})
        bullet = [ln for ln in md.split("\n") if ln.startswith("- **C**")][0]
        assert "don't change" not in bullet
        assert "for this session only" in bullet and "the session after it was saved" in bullet
    applied = _md({"C": res(state=hc.APPLIED, value=101.5, set_on="2026-11-20", **UNREAD)})
    assert "its stop is held at \\$101.50, carried from 2026-11-20, for this session only" in applied


def test_item3_a_mixed_set_keeps_the_fixable_header_and_per_row_wording():
    held = {"A": res(state=hc.APPLIED, value=101.5, set_on="2026-11-20"),
            "C": res(state=hc.APPLIED, value=50.0, set_on="2026-11-20", **UNREAD)}
    md = _md(held)
    assert md.split("\n")[0] == ("⚠️ **Stop basis: A and C are on carried stops until the trade "
                                 "journal is fixed.**")
    a = [ln for ln in md.split("\n") if ln.startswith("- **A**")][0]
    c = [ln for ln in md.split("\n") if ln.startswith("- **C**")][0]
    assert "while your trades in this position don't change." in a
    assert "for this session only" in c


def test_item3_error_rows_and_fixable_rows_are_unchanged():
    err = _md({"C": res(**UNREAD)})
    assert err.split("\n")[0] == "⚠️ **Stop basis: the stop for C isn't protected against a slow fall.**"
    assert _md({"A": res(state=hc.APPLIED, value=101.5, set_on="2026-11-20")}).split("\n")[0] == (
        "⚠️ **Stop basis: A is on a carried stop until the trade journal is fixed.**")


# ── item 8: the fix line ─────────────────────────────────────────────────────
def test_item8_the_fix_line_says_the_full_history_stop_can_return():
    md = _md({"A": res()})
    assert md.split("\n")[-1] == (
        f"Fix the journal in {sbn.FIX_POINTER}; the full-history stop can return once the "
        "shares agree.")
    assert "the full stop returns" not in md


# ── item 9: NOTE_NO_TRAIL_CARRIED ────────────────────────────────────────────
def test_item9_the_carried_note_says_the_saved_stop_can_be_checked():
    assert hw.NOTE_NO_TRAIL_CARRIED == (
        "It does not trail on its own; a saved stop keeps it from moving down while your "
        "trades in this position don't change and the saved stop can be checked.")
    assert hw.NOTE_NO_TRAIL == "It does not trail, and it can move down as the price falls."


# ── item 7: the docstring ────────────────────────────────────────────────────
def test_item7_the_carry_docstring_no_longer_says_not_wired():
    assert "NOT WIRED" not in (hc.__doc__ or "")
    assert "held_stop_wiring" in (hc.__doc__ or "")


# ── item 5: the floor's own label, the portfolio columns, from_row ───────────
def _loaded(price=140.0):
    return {T: {"current_price": price, "stop": 1.0, "sector": "Technology",
                "rec": {"icon": "G", "label": "Buy"}, "total": 70}}


def _port_for(auto):
    return pf.build_portfolio_df(HOLD, _loaded(), manual_stops=None, held_stops={T: auto})


def test_item5_the_floor_applied_branch_stores_its_label(s, saved):   # noqa: F811
    floors, row, full_res = saved
    eff = _fallback(s, 120, floors)
    assert eff["floor"]["state"] == hf.APPLIED
    assert eff["floor"]["label"] == hw.label_for(eff["basis"], eff["binding"], eff["ratchet_label"])
    for fl in (_fallback(s, 120, {})["floor"], _fallback(s, 120, None)["floor"],
               full_res["floor"]):
        assert "label" not in fl                  # only the APPLIED branch stores it


def test_item5_saved_label_prefers_the_floor_label_over_a_carried_result_label():
    h = {"label": hw.LABEL_CARRIED, "basis": "partial", "binding": "trailing",
         "floor": {"state": "applied", "value": 100.0, "set_on": "2026-11-20",
                   "label": "Trailing Stop"},
         "components": {"entry": 90.0}}
    rows = [x for x in hv.component_rows(h) if x["kind"] == "saved"]
    assert len(rows) == 1 and rows[0]["label"] == "Trailing Stop (saved)"
    assert hv._saved_label(h) == "Trailing Stop"
    # a floor dict without a label (an older cached result), and a hand-built dict: as before
    old = dict(h, floor={"state": "applied", "value": 100.0, "set_on": None})
    assert hv._saved_label(old) == hw.LABEL_CARRIED
    assert hv._saved_label({"basis": "full", "binding": "entry"}) == "Entry Stop"


def test_item5_portfolio_columns_and_from_row(s, saved):   # noqa: F811
    floors, row, _ = saved
    eff = _fallback(s, 120, floors)
    r = _port(s, eff).iloc[0]
    assert r["Stop Saved Label"] == eff["floor"]["label"]
    assert hv.from_row(r)["saved_label"] == eff["floor"]["label"]
    for not_bound in (_fallback(s, 120, {}), _fallback(s, 120, None)):
        r2 = _port(s, not_bound).iloc[0]
        assert pd.isna(r2["Stop Saved Label"])
        assert hv.from_row(r2)["saved_label"] is None


def test_item5_floor_and_carry_both_bind_the_floor_row_keeps_its_own_label():
    auto = {"stop": 120.0, "label": hw.LABEL_CARRIED, "basis": "partial", "binding": "trailing",
            "ratchet_label": None, "atr_last": 2.0,
            "components": {"entry": 80.0, "trailing": 100.0, "ratchet": None},
            "floor": {"state": "applied", "value": 110.0, "set_on": date(2026, 11, 20),
                      "label": "Trailing Stop"},
            "carry": {"state": "applied", "value": 120.0, "set_on": date(2026, 11, 25)}}
    r = _port_for(auto).iloc[0]
    assert r["Stop Type"] == hw.LABEL_CARRIED and r["Stop Saved Label"] == "Trailing Stop"
    h = hv.from_row(r)
    kinds = {x["kind"]: x["label"] for x in hv.component_rows(h)}
    assert kinds["saved"] == "Trailing Stop (saved)" and kinds["carried"] == "Carried Stop"
    assert "Carried Stop (saved)" not in kinds.values()
    # what_if still names the carried stop as the binding one, as before
    w = hv.what_if(h, 100.0, AVG)
    assert w["saved_label"] == hw.LABEL_CARRIED


def test_item5_a_carried_ratchet_keeps_its_tier_label_through_from_row():
    tier = C.STOP_RATCHET_LEVELS[0][2]
    auto = {"stop": 120.0, "label": hw.LABEL_CARRIED, "basis": "partial", "binding": "ratchet",
            "ratchet_label": tier,
            "components": {"entry": 80.0, "trailing": None, "ratchet": 120.0},
            "carry": {"state": "applied", "value": 120.0, "set_on": date(2026, 11, 25)}}
    r = _port_for(auto).iloc[0]
    assert r["Stop Type Auto"] == hw.LABEL_CARRIED and r["Stop Ratchet Label"] == tier
    h = hv.from_row(r)
    assert h["ratchet_label"] == tier
    assert [x["label"] for x in hv.component_rows(h) if x["kind"] == "ratchet"] == [tier]
    # no auto stop / no label: None, never a NaN
    none_r = _port_for({"stop": None, "basis": "unavailable"}).iloc[0]
    assert pd.isna(none_r["Stop Ratchet Label"]) and hv.from_row(none_r)["ratchet_label"] is None


def test_item5_old_frames_without_the_new_columns_read_as_before():
    row = {"Auto Stop": 100.0, "Stop Basis": "full", "Stop Type Auto": "Trailing Stop",
           "Stop Saved": 99.0, "Stop Saved On": "2026-11-20"}
    h = hv.from_row(row)
    assert h["saved_label"] is None and h["ratchet_label"] is None
    assert hv._saved_label(h) == "Trailing Stop"
    ratchet = C.STOP_RATCHET_LEVELS[0][2]
    assert hv.from_row({**row, "Stop Type Auto": ratchet})["ratchet_label"] == ratchet


def test_item5_the_existing_columns_are_unchanged():
    auto = {"stop": 120.0, "label": "Trailing Stop", "basis": "full", "binding": "trailing",
            "components": {"trailing": 120.0}}
    r = _port_for(auto).iloc[0]
    for col, val in (("Stop", 120.0), ("Stop Type", "Trailing Stop"), ("Auto Stop", 120.0),
                     ("Stop Basis", "full")):
        assert r[col] == val
    assert pd.isna(r["Stop Saved"]) and pd.isna(r["Stop Carried"])


# ── item 6: explainer_intro ──────────────────────────────────────────────────
def test_item6_explainer_intro_header_and_carried_sentence():
    base = {"basis": "full"}
    plain = hv.explainer_intro(base, [{"kind": "entry"}, {"kind": "trailing"}])
    assert plain["carried"] is None
    assert plain["header"].startswith("Your automatic stop is the **highest** of up to three parts.")
    assert "completed trading days only" in plain["header"] and "up to three parts" in plain["header"]
    car = hv.explainer_intro({"basis": "partial"}, [{"kind": "entry"}, {"kind": "carried"}])
    assert car["header"] != plain["header"] and "carried" in car["header"]
    assert "three parts" in car["header"]
    assert car["carried"] == ("The carried stop is listed as well because it is higher than "
                              "today's figure; your automatic stop is held at it while your "
                              "trades in this position don't change.")
    assert set(car) == {"header", "carried"}


def test_item6_no_automatic_stop_means_no_header_and_nothing_carried():
    for h in ({"basis": "unavailable"}, {"basis": "unavailable", "carry": {"state": "applied"}}):
        got = hv.explainer_intro(h, [])
        assert got == {"header": None, "carried": None}
    assert hv.explainer_intro(None, None) == {"header": None, "carried": None}
    junk = hv.explainer_intro({"basis": "full"}, "not a list")
    assert junk["carried"] is None and junk["header"]


def test_item6_a_carried_row_from_the_real_component_rows():
    days, _, fall = falling()
    raw = build(fall, days[60], {})
    eff = build(fall, days[60], {T: mrow(fall, days, 60, round(raw["stop"] + 5.0, 2))})
    rows = hv.component_rows(eff)
    assert any(x["kind"] == "carried" for x in rows)
    assert hv.explainer_intro(eff, rows)["carried"]
    assert hv.explainer_intro(raw, hv.component_rows(raw))["carried"] is None

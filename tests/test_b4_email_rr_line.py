"""B4 C1 (EmailRrBelowBarUnflagged): the 09:45 email's TOP pick card and each 11:30
pull-back card state the same entry R:R line 🏠 Home's Grow Today card shows, built by the
same function (`grow_rr_note.card_note`). Plain text, escaped at the sink. Nothing printed
when the R:R meets the bar. Also on each OTHER 🏠 GROW TODAY PICKS row (C5c, owner Q3 2026-12-27: the
same helper and text; it was left off the old "Other setups" rows until then).
"""
import ast
import html as _html
import inspect

import pytest

from stock_analyzer import grow_rr_note, notify
from tests import test_one_morning_email_cron as cron_t

T = "2026-01-15 08:00:00"
SIZING = {"entry_lo": 100.0, "entry_hi": 105.0, "shares": 10, "total_cost": 1020.0,
          "stop": 95.0, "port_pct": 2.0}
BASE = {"ticker": "AAA", "composite_score": 75.0, "score": 80.0, "sector": "Tech",
        "conviction": "High", "day_change": 4.5, "thesis": "Strong momentum",
        "sizing": SIZING}


def _pick(rr=None, **extra):
    d = dict(BASE, **extra)
    if rr is not None:
        d["entry_rr"] = rr
    return d


def _ok(rr):
    return {"state": "ok", "rr": rr}


def _daily(pick, others=()):
    return notify.render_daily_action_email(pick, [], list(others), T)[1]


def _expect(entry_rr):
    return _html.escape(grow_rr_note.card_note(entry_rr)["text"])


# ── 09:45 top card ────────────────────────────────────────────────────────────

def test_l1_top_pick_below_bar_states_the_line_once():
    html = _daily(_pick(_ok(1.6)))
    assert html.count("Entry R:R") == 1
    assert "Entry R:R 1.6:1." in html
    assert _expect(_ok(1.6)) in html


def test_l2_bar_boundary():
    assert "Entry R:R 1.97:1." in _daily(_pick(_ok(1.97)))
    assert "Entry R:R" not in _daily(_pick(_ok(2.0)))
    assert "Entry R:R" not in _daily(_pick(_ok(2.5)))


def test_l3_no_upside_is_escaped():
    rr = {"state": "no_upside", "rr": None}
    html = _daily(_pick(rr))
    assert _expect(rr) in html
    assert "today&#x27;s price" in html
    assert "today's price" not in html.split("no upside")[1].split("</div>")[0]


def test_l4_unknown_why_wording_and_hostile_why():
    html = _daily(_pick({"state": "unknown", "rr": None, "why": "missing_input"}))
    assert "(a price, target or stop was missing)" in html
    hostile = {"state": "unknown", "rr": None, "why": "<b>x"}
    h2 = _daily(_pick(hostile))
    assert "(an input was missing)" in h2
    assert "<b>x" not in h2
    assert _expect(hostile) in h2


def test_l5_missing_entry_rr_key_prints_not_measured():
    html = _daily(_pick())
    assert "(it wasn&#x27;t measured for this card)" in html
    assert html.count("Entry R:R") == 1


def test_l6_other_buys_rows_get_the_same_line_as_the_pick():
    # C5c inverts the old "no line on an other row": each OTHER 🏠 GROW TODAY PICKS row carries Grow's own
    # entry R:R sentence (`_rr_line_html`, the helper the top pick uses), none when it clears the bar
    other = _pick(_ok(1.4), ticker="CCC", composite_score=70.0, sector="Energy")
    html = _daily(_pick(_ok(1.6)), others=[other])
    assert "OTHER 🏠 GROW TODAY PICKS" in html and "OTHER SETUPS" not in html and "CCC" in html
    assert html.count("Entry R:R") == 2
    assert "Entry R:R 1.6:1." in html and "Entry R:R 1.4:1." in html
    # the "other" row has none when it clears the bar, even when the top pick is below it
    clears = _pick(_ok(2.5), ticker="CCC", composite_score=70.0, sector="Energy")
    html2 = _daily(_pick(_ok(1.6)), others=[clears])
    assert html2.count("Entry R:R") == 1 and "Entry R:R 1.6:1." in html2
    # an other row with no entry_rr says it couldn't be measured
    bare = _pick(ticker="CCC", composite_score=70.0, sector="Energy")
    html3 = _daily(_pick(_ok(2.5)), others=[bare])
    assert "(it wasn&#x27;t measured for this card)" in html3


def test_line_sits_between_budget_note_and_wash_note():
    html = notify.render_daily_action_email(
        _pick(_ok(1.6)), [], [], T, wash_notes={"AAA": "WASHNOTE-AAA"})[1]
    assert html.index("Entry R:R 1.6:1.") < html.index("WASHNOTE-AAA")


# ── 11:30 pull-back cards ─────────────────────────────────────────────────────

def test_l7_intraday_two_entries_one_line_under_the_right_ticker():
    e1 = dict(_pick(_ok(1.6), ticker="LOW"), intraday_drop_pct=-2.0)
    e2 = dict(_pick(_ok(2.5), ticker="HIGH"), intraday_drop_pct=-2.5)
    html = notify.render_intraday_entry_email([e1, e2], -0.5, T)[1]
    assert html.count("Entry R:R") == 1
    assert "Entry R:R 1.6:1." in html
    # card boundary: the line is inside the first card, before the second card's ticker
    first_card = html.split("PULLBACK ENTRY WINDOW")[1]
    assert "Entry R:R" in first_card
    second_card = html.split("PULLBACK ENTRY WINDOW")[2]
    assert "Entry R:R" not in second_card


# ── goldens (L8): fixture gets a bar-clearing entry_rr, expected text unchanged ──

def test_l8_a_bar_clearing_fixture_leaves_the_render_unchanged():
    with_rr = _daily(_pick(_ok(2.5)))
    # same render as a card whose entry_rr is any other clearing value
    assert with_rr == _daily(_pick(_ok(3.0)))
    assert "Entry R:R" not in with_rr


# ── L9: the cron, end to end ──────────────────────────────────────────────────

def test_l9_cron_top_pick_keeps_entry_rr_to_the_sent_body(monkeypatch):
    pick = cron_t._pick("AAA")
    pick["entry_rr"] = _ok(1.4)
    r = cron_t.Run(monkeypatch, [pick])
    assert len(r.sent) == 1
    assert r.html.count("Entry R:R 1.4:1.") == 1


def test_l9b_cron_clearing_pick_prints_no_line(monkeypatch):
    pick = cron_t._pick("AAA")
    pick["entry_rr"] = _ok(2.5)
    r = cron_t.Run(monkeypatch, [pick])
    assert len(r.sent) == 1
    assert "Entry R:R" not in r.html


# ── L10: ETF parity with Home ─────────────────────────────────────────────────

def test_etf_pick_matches_home_text_known_defect():
    # Register row "EtfPickRrNoPriceData": an ETF pick's entry_rr is "no_bundle" ("no price
    # data for it"), which is wrong for an ETF. This pins PARITY with Home's text until
    # that row is fixed in grow_rr_note (both surfaces change together).
    etf = _pick({"rr": None, "state": "unknown", "why": "no_bundle"}, asset_type="etf")
    assert "Entry R:R couldn&#x27;t be measured (no price data for it)." in _daily(etf)
    assert (grow_rr_note.card_note(etf["entry_rr"])["text"]
            == "Entry R:R couldn't be measured (no price data for it).")


# ── L11: wiring ───────────────────────────────────────────────────────────────

def _calls(fn_name, callee):
    tree = ast.parse(inspect.getsource(notify))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == fn_name)
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id == callee:
                return True
            if isinstance(f, ast.Attribute) and f.attr == callee:
                return True
    return False


@pytest.mark.parametrize("renderer", ["render_daily_action_email",
                                      "render_intraday_entry_email"])
def test_l11_renderers_call_the_line_helper(renderer):
    assert _calls(renderer, "_rr_line_html")


def test_l11_helper_calls_card_note():
    assert _calls("_rr_line_html", "card_note")


def test_helper_never_raises_on_a_non_dict():
    assert notify._rr_line_html(None).count("Entry R:R") == 1   # not measured, as Home
    assert notify._rr_line_html("x").count("Entry R:R") == 1

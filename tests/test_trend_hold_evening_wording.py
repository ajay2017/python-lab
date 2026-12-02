"""TrendAsOfEveningWording + HeldFlatOverflowHeaders (docs/bug-register.md, owner question
2026-12-01 5:51 PM ET and the round (b) C3 review).

After the close the trend wording reads "as of Mon Nov 30 close" on a Tuesday evening: true
(the read is the session before today, all day, by design) but puzzling.  On an after-close
day the clause "today's close is read tomorrow" is added INSIDE the as-of
parentheses (`also_clause`, `hero_clause`) or as a sentence (`banner`); every other path is
byte-identical.  `HELD_OVERFLOW_HEADER` / `flat_held_note` give the trend-held days'
overflow and flat-day boxes their own wording.  Also pins the invariant that keeps the
buying-day FOOTER off held days: every non-trend whole-day hold returns `overflow_picks` /
`flat_day_held` empty.  No network, no DB."""
import json
from datetime import date, datetime
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import daily_briefing, entry_day_view as edv
from stock_analyzer import trend_hold as th
from tests import test_entry_hold_c4b as c4b
from tests import test_grow_today_golden as golden
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

ET = ZoneInfo("America/New_York")
_NOW = datetime(2026, 12, 1, 10, 0, tzinfo=ET)          # Tue: as-of Mon 2026-11-30


def _result(label):
    return {"as_of": date(2026, 11, 30),
            "indices": [{"symbol": "^GSPC", "label": label, "reason": "below both averages",
                         "confirm_k": 3}],
            "sectors": [], "not_checked": []}


HOLD_F = th.state_from(_result("falling"), _NOW)
CLEAR_S = th.state_from(_result("steady"), _NOW)
UNKNOWN = th.state_from(None, _NOW)

FRAG = "today's close is read tomorrow"


# ═════════════════════ TrendAsOfEveningWording ════════════════════════════════
def test_fragment_is_one_module_constant_typed_once():
    assert th._AFTER_CLOSE_READ == FRAG
    import pathlib
    src = (pathlib.Path(th.__file__)).read_text(encoding="utf-8")
    assert src.count("close is read tomorrow") == 1


def test_after_close_phrase_never_says_next_session():
    # an after-close day always runs today-from-close-to-midnight on a trading day, so
    # "tomorrow" is true on every one (Friday / holiday eve and half days included);
    # "the next session" was false on those.
    for s in (th._AFTER_CLOSE_READ, th._AFTER_CLOSE_SENTENCE,
              th.also_clause(HOLD_F, after_close=True),
              th.hero_clause(HOLD_F, after_close=True),
              th.hero_clause(HOLD_F, lead=True, after_close=True),
              th.banner(HOLD_F, ["A"], after_close=True)["body"],
              th.banner(HOLD_F, [], after_close=True)["body"]):
        assert "next session" not in s
    assert th._AFTER_CLOSE_SENTENCE == "Today's close is read tomorrow."


def test_also_clause_after_close_hold():
    assert th.also_clause(HOLD_F, after_close=True) == (
        "Also held by the market trend: the S&P 500 read Falling (as of Mon Nov 30 close; "
        "today's close is read tomorrow); that hold clears on the first day after "
        "an S&P 500 close that reads Steady or Rising.")


def test_also_clause_other_paths_unchanged():
    assert th.also_clause(HOLD_F) == (
        "Also held by the market trend: the S&P 500 is Falling (as of Mon Nov 30 close), so "
        "new entries stay held after this clears, until an S&P 500 close reads Steady or "
        "Rising.")
    assert th.also_clause(HOLD_F, after_close=False) == th.also_clause(HOLD_F)
    unk = ("Also held: the S&P 500 trend couldn't be read, so new entries stay held until "
           "it can be.")
    assert th.also_clause(UNKNOWN) == unk and th.also_clause(UNKNOWN, after_close=True) == unk
    assert th.also_clause(CLEAR_S, after_close=True) is None
    assert th.also_clause(None, after_close=True) is None


def test_hero_clause_after_close_hold_and_lead():
    assert th.hero_clause(HOLD_F, after_close=True) == (
        "The S&P 500 trend also holds them (Falling, as of Mon Nov 30 close; today's close is "
        "read tomorrow).")
    assert th.hero_clause(HOLD_F, lead=True, after_close=True) == (
        "The S&P 500 trend also holds new entries (Falling, as of Mon Nov 30 close; today's "
        "close is read tomorrow).")


def test_hero_clause_other_paths_unchanged():
    assert th.hero_clause(HOLD_F) == ("The S&P 500 trend also holds them (Falling, as of "
                                      "Mon Nov 30 close).")
    assert th.hero_clause(HOLD_F, lead=True) == (
        "The S&P 500 trend also holds new entries (Falling, as of Mon Nov 30 close).")
    assert th.hero_clause(HOLD_F, after_close=False) == th.hero_clause(HOLD_F)
    for lead in (False, True):
        tail = "new entries" if lead else "them"
        want = f"The S&P 500 trend couldn't be read, which also holds {tail}."
        assert th.hero_clause(UNKNOWN, lead=lead) == want
        assert th.hero_clause(UNKNOWN, lead=lead, after_close=True) == want
        assert th.hero_clause(CLEAR_S, lead=lead, after_close=True) is None
    assert th.hero_clause(None, after_close=True) is None


def test_banner_after_close_adds_the_sentence_before_clears():
    plain = th.banner(HOLD_F, ["AAA", "BBB"])
    late = th.banner(HOLD_F, ["AAA", "BBB"], after_close=True)
    assert late["title"] == plain["title"]
    assert late["body"] == plain["body"].replace(
        "Clears on the first", "Today's close is read tomorrow. Clears on the first")
    assert late["body"] != plain["body"]
    assert late["body"].index("Today's close is read tomorrow.") < \
        late["body"].index("Clears ")


def test_banner_after_close_no_held_names():
    plain = th.banner(HOLD_F, [])
    late = th.banner(HOLD_F, [], after_close=True)
    assert " Today's close is read tomorrow. Clears " in late["body"]
    assert late["title"] == plain["title"]
    assert plain["body"].endswith(f"{th._HOLD_TEXT} (below both averages). "
                                  f"Clears {th._CLEARS_HOLD}.")


def test_banner_other_paths_unchanged():
    assert th.banner(HOLD_F, ["AAA"], after_close=False) == th.banner(HOLD_F, ["AAA"])
    assert "close is read" not in th.banner(HOLD_F, ["AAA"])["body"]
    assert th.banner(UNKNOWN, ["AAA"], after_close=True) == th.banner(UNKNOWN, ["AAA"])
    assert th.banner(CLEAR_S, ["AAA"], after_close=True) is None
    assert th.banner(None, ["AAA"], after_close=True) is None


def test_no_dollar_or_bold_in_the_after_close_strings():
    for s in (th.also_clause(HOLD_F, after_close=True),
              th.hero_clause(HOLD_F, after_close=True),
              th.hero_clause(HOLD_F, lead=True, after_close=True),
              th.banner(HOLD_F, ["A"], after_close=True)["body"]):
        assert "$" not in s and "**" not in s


def _early_hold(phase):
    return {"check": "tone_not_today", "phase": phase, "reason": "x", "clears_when": "y",
            "banner": "⏸ held.", "session": None}


def _grow(entry_hold):
    return {"tone": "bull", "entry_hold": entry_hold, "message": None, "new_picks": [],
            "add_positions": [], "overflow_picks": [], "flat_day_held": []}


def test_hero_line_passes_after_close_only_for_an_after_close_hold():
    after = edv.day_state(th.apply_to_grow(_grow(_early_hold("after_close")), HOLD_F),
                          tone="bull")["hero_line"]
    pre = edv.day_state(th.apply_to_grow(_grow(_early_hold("pre_open")), HOLD_F),
                        tone="bull")["hero_line"]
    assert after.endswith("(Falling, as of Mon Nov 30 close; " + FRAG + ").")
    assert pre.endswith("(Falling, as of Mon Nov 30 close).") and FRAG not in pre


# ═════════════════════ HeldFlatOverflowHeaders ════════════════════════════════
def test_held_overflow_header_text():
    assert th.HELD_OVERFLOW_HEADER == (
        "✔ Cleared every check except the market trend — not one of today's would-be picks")


def test_flat_held_note_states():
    assert th.flat_held_note(HOLD_F) == (
        "Today the S&P 500 trend also holds these names, whatever the flat-day bar says.")
    assert th.flat_held_note(UNKNOWN) == (
        "Today the S&P 500 trend couldn't be read, which also holds these names.")
    assert th.flat_held_note(CLEAR_S) is None
    assert th.flat_held_note(None) is None
    assert th.flat_held_note("hold") is None


def test_held_header_and_note_wording_rules():
    for s in (th.HELD_OVERFLOW_HEADER, th.flat_held_note(HOLD_F), th.flat_held_note(UNKNOWN)):
        assert "$" not in s and "**" not in s
        assert "Ready" not in s
    json.dumps([th.HELD_OVERFLOW_HEADER, th.flat_held_note(HOLD_F)])


# ═════ the invariant: a non-trend whole-day hold empties overflow / flat-held ═════
def _run_kw(s, ctx, **kw):
    """test_entry_hold_c4b._run with the extra `_grow_today` kwargs (macro / journal unread)."""
    port_df = make_port_df(s["port_rows"]) if s["port_rows"] else None
    scanner = golden._scanner_df(s["rows"]) if s["rows"] else None

    class _Clk(golden._FixedDT):
        _h, _m = s["clock"]

    with mock.patch.object(daily_briefing, "_dt", _Clk):
        return daily_briefing._grow_today(
            port_df, scanner, s["news"], s["held_data"], c4b.TODAY, 100_000.0, ctx,
            act_today=s["act_today"], review_list=s["review_list"],
            composites=s["composites"], earnings_lookup=s["earnings"],
            macro_events=s["macro"], movers=s["movers"], etf_candidates=s["etf"], **kw)


_OPEN = datetime(2026, 10, 15, 10, 0, tzinfo=ET)


def _ctx(read_at, **kw):
    return c4b._read(read_at, **kw)


_CASES = {
    "pre_open": (lambda: _ctx(datetime(2026, 10, 15, 8, 0, tzinfo=ET)), {}),
    "after_close": (lambda: _ctx(datetime(2026, 10, 15, 16, 0, tzinfo=ET)), {}),
    "tone_unread": (lambda: _ctx(_OPEN, tone_available=False), {}),
    "macro_unread": (lambda: _ctx(_OPEN), {"macro_unread": True}),
    "journal_unread": (lambda: _ctx(_OPEN), {"trades_unread": True}),
    "bear": (lambda: _ctx(_OPEN, tone="bear", sp500_pct=-2.0), {}),
}


@pytest.mark.parametrize("name", list(_CASES))
def test_every_non_trend_whole_day_hold_returns_no_overflow_or_flat_held(name):
    make_ctx, kw = _CASES[name]
    g = _run_kw(c4b._scn(), make_ctx(), **kw)
    # it really is a held / protected day, not a full evaluation
    assert g["entry_hold"] is not None or g["tone"] == "bear", name
    assert g["overflow_picks"] == [] and g["flat_day_held"] == [], name
    assert g["new_picks"] == [] and g["add_positions"] == [], name


def test_control_a_full_evaluation_day_is_not_held():
    g = _run_kw(c4b._scn(), _ctx(_OPEN))
    assert g["entry_hold"] is None and g["new_picks"]

"""A6 C11a (lead, failing first; spec c:/tmp/a6_handoff/a6_c11_spec.md incl. its ADVERSARIAL PASS, which
supersedes sections 1-7 where they conflict): ONE page-top banner states the page-scope decision after a trade.

`stale_withhold.banner(*, surface, book, holdings_read, frame_current, frame_stale, refresh_error, outage_at,
stamps, epoch, kept_count)` -> {"state", "lines", "button", "frame_notices"}. Pure, never raises.

Groups (spec section 6, numbered in the test names):
  01 current says nothing        02 changed (exact text)      03 unread            04 holdings unread
  05 changed strings (R1 stop, N1 kept, N3 clauses)           06 offline after a trade (R1 synthetic form)
  07 outage (R3 / N5)            08 refresh error precedes outage                  09 figure surfaces
  10 caption tier (ph)           11 line B drops Home keys    12 non-Home only: no button
  13 My Edge own mirrors         14 time-context matrix       15 phrase guard      16 never raises (N7)
  17 button == in-card rule      18 decision / figure split   19 decide_stale_banner caption tier only
  N2 control: the Analysis surface's other keys stay
  20-24 app.py wiring (render only; nothing imports app.py)

Wording the spec section 1 gave in pre-adversarial form is pinned in the post-adversarial form (R2 / R3 / N3 / N4 /
N5 / N7). Where the spec left a wording open the choice made here is called out in the test's comment.

Every test that needs the new surface fails (red) with a clear message while `stale_withhold.banner` /
`DECISION_SURFACES` do not exist, instead of erroring the module. A few tests are controls that pass today
(marked "control")."""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from stock_analyzer import coord_freshness as cf
from stock_analyzer import stale_withhold as sw
from tests._ast_cache import shared_tree, source_segment
from tests.test_stale_withhold import BOOK, _memo, _row, _sig

_ROOT = Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
ET = ZoneInfo("America/New_York")

DECISION = ("judge", "sm", "aa", "ra", "pa", "an", "wl", "tj", "me", "cw", "ph", "sc", "rp")   # ph: HealthOtherDimensionCopy; sc: 1b C3c; rp: A8 C2-3
FIGURE = ("pi", "macro", "tr", "acct", "ec")
_SURFACES_ALL = [s for s in cf.SURFACE_KEYS if s != "dock"] + ["", "brand_new_page"]
_UNKNOWN = ("", "brand_new_page")

H = sw._HOME
T = sw._TAILS["page"]
AT = "10:05 AM"

# ── the exact strings (spec section 1 text table, post adversarial pass) ──────────────────────────────────
_CHG_HEAD = f"⚠️ No decision below from {H}'s last check on anything that depends on your whole book"
_STOP_NAMED = f" A stop exit {H} called on a name you traded is re-checked from your new share count."
_STOP_ANY = f" A stop exit {H} called is re-checked from your new share count."
_KEPT = f" A call {H} made from one name's own data, on a name you didn't trade, still stands."
_CL_REFRESH = " and the refresh after your last change didn't finish"      # N3 wording (spec 1 clause, reworded)
_CL_FRAME = f" and {H} hasn't rebuilt your holdings since"


def _cl_outage(at=AT):
    return f" and the rebuild at {at} couldn't load market data for one or more holdings"       # R3


def _chg(names="", clause="", stop="", kept=""):
    return f"{_CHG_HEAD}{names}: your holdings or sectors changed after it{clause}.{stop}{kept} {T}"


_UNREAD = f"⚠️ No decision below on anything from {H}: {sw._WHY_UNREAD}. {T}"
_HOLDINGS_UNREAD = f"⚠️ No decision below on anything from {H}: your holdings couldn't be read."
_REFRESH_DEC = (f"⚠️ No decision below from {H}'s last check on anything that depends on your whole book: "
                f"the refresh after your last change didn't finish. {T}")
_REFRESH_FIG = f"⚠️ The holdings below are from before your last change: the refresh after it didn't finish. {T}"
_FRAME_FIG = f"⚠️ The holdings below are from before your last change: {H} hasn't rebuilt them since. {T}"
_EXC_TEXT = (f"⚠️ No decision below from {H}'s last check on anything that depends on your whole book: "
             f"this page couldn't check it against your holdings. {T}")


def _outage_open(at):
    return (f"The rebuild at {at} couldn't load market data for one or more holdings"
            if isinstance(at, str) and at.strip() and at == AT
            else "The last rebuild couldn't load market data for one or more holdings")


def _outage_dec(at=AT):
    return f"⚠️ {_outage_open(at)}, so anything below is from {H}'s last finished check. {T}"


def _outage_fig(at=AT):
    return f"⚠️ {_outage_open(at)}, so the holdings below are from its last finished build. {T}"


def _unread_outage(at=AT):
    return (f"⚠️ No decision below on anything from {H}: {sw._WHY_UNREAD}, and the rebuild at {at} "
            f"couldn't load market data for one or more holdings. {T}")


# ── fixtures ─────────────────────────────────────────────────────────────────────────────────────────────
EPOCH = 2


def _bk(state, touched=None, sold=None):
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


CUR = _bk(sw.CURRENT, frozenset(), frozenset())
OFF = _bk(sw.OFFLINE)
UNR = _bk(sw.UNREAD)


def _chb(touched=frozenset({"PAY"})):
    return _bk(sw.CHANGED, touched, frozenset())


_FRESH = {k: EPOCH for k in cf.PORTFOLIO_DEPENDENT_KEYS}
_STALE = {k: EPOCH - 1 for k in cf.PORTFOLIO_DEPENDENT_KEYS}


def _need(name):
    obj = getattr(sw, name, None)
    if obj is None:
        pytest.fail(f"stale_withhold.{name} does not exist yet (A6 C11 not built)")
    return obj


def _b(**over):
    """stale_withhold.banner with neutral defaults: a CURRENT book, nothing stale, no failures. `frame_current`
    defaults False so a CHANGED book carries no stop sentence unless a test turns it on (R1)."""
    kw = dict(surface="ra", book=CUR, holdings_read=True, frame_current=False, frame_stale=False,
              refresh_error=None, outage_at=None, stamps=dict(_FRESH), epoch=EPOCH, kept_count=None)
    kw.update(over)
    return _need("banner")(**kw)


def _shape(r):
    assert isinstance(r, dict)
    assert set(r) == {"state", "lines", "button", "frame_notices"}
    assert isinstance(r["lines"], tuple)
    for ln in r["lines"]:
        assert set(ln) == {"tone", "text"} and ln["tone"] in ("warning", "caption")
        assert isinstance(ln["text"], str) and ln["text"]
    assert r["button"] in ("draw", "suppress", None)
    assert isinstance(r["frame_notices"], bool)


def _one(r, state, text, button="draw", tone="warning", frame_notices=True):
    _shape(r)
    assert r["state"] == state
    assert r["lines"] == ({"tone": tone, "text": text},), r["lines"]
    assert r["button"] == button
    assert r["frame_notices"] is frame_notices


def _texts(r):
    return [ln["text"] for ln in r["lines"]]


NOTHING = {"state": None, "lines": (), "button": None, "frame_notices": True}


class _Boom:
    def __bool__(self):
        raise RuntimeError("no truth value")

    def __str__(self):
        raise RuntimeError("no str")


class _BoomMap(Mapping):
    def __getitem__(self, k):
        raise RuntimeError("boom")

    def __iter__(self):
        raise RuntimeError("boom")

    def __len__(self):
        raise RuntimeError("boom")


# ═══ 01 a CURRENT book with nothing stale says nothing, on every surface ═════════════════════════════════
@pytest.mark.parametrize("surface", _SURFACES_ALL)
def test_01_current_says_nothing(surface):
    r = _b(surface=surface, book=CUR, frame_current=True, stamps=dict(_FRESH))
    _shape(r)
    assert r == NOTHING


@pytest.mark.parametrize("surface", ["ra", "pi", "acct", ""])
def test_01_current_with_no_stamps_at_all_says_nothing(surface):
    """ABSENT is never STALE: a page visited before Home (no stamps) is silent."""
    for stamps in (None, {}):
        assert _b(surface=surface, book=CUR, stamps=stamps) == NOTHING


# ═══ 02 changed draws on every decision surface, exact text ══════════════════════════════════════════════
@pytest.mark.parametrize("surface", list(DECISION) + list(_UNKNOWN))
@pytest.mark.parametrize("touched, names", [
    (frozenset({"PAY"}), " or on PAY"),
    (frozenset(), ""),
    (None, " or on any single holding"),
])
def test_02_changed_draws_on_every_decision_surface(surface, touched, names):
    r = _b(surface=surface, book=_chb(touched))
    _one(r, "changed", _chg(names))


@pytest.mark.parametrize("surface", DECISION)
def test_02_changed_with_a_live_frame_adds_the_stop_sentence_everywhere(surface):
    r = _b(surface=surface, book=_chb(frozenset({"PAY"})), frame_current=True)
    _one(r, "changed", _chg(" or on PAY", stop=_STOP_NAMED))


# ═══ 03 unread ═══════════════════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("surface", list(DECISION) + list(_UNKNOWN))
def test_03_unread_draws_with_the_refresh_button(surface):
    _one(_b(surface=surface, book=UNR), "unread", _UNREAD)


def test_03_unread_text_is_built_from_the_module_constants():
    # control for the literal in the spec table: the pieces exist and read as the spec says
    assert H == "🏠 Home" and T == "🔄 Refresh from Home."
    assert sw._WHY_UNREAD == "🏠 Home hasn't checked today's holdings yet"
    assert _UNREAD == ("⚠️ No decision below on anything from 🏠 Home: 🏠 Home hasn't checked today's "
                       "holdings yet. 🔄 Refresh from Home.")


# ═══ 04 holdings unread: suppress, no Refresh ════════════════════════════════════════════════════════════
@pytest.mark.parametrize("surface", list(DECISION) + list(_UNKNOWN))
def test_04_holdings_unreadable_claims_the_button_slot_and_draws_none(surface):
    r = _b(surface=surface, book=UNR, holdings_read=False)
    _one(r, "holdings_unread", _HOLDINGS_UNREAD, button="suppress")
    assert "Refresh" not in r["lines"][0]["text"]


def test_04_holdings_read_flag_only_matters_for_an_unread_book():
    # control: a CURRENT book with holdings_read True is untouched by the flag
    assert _b(surface="ra", book=CUR, holdings_read=True) == NOTHING


# ═══ 05 changed strings ══════════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("touched, names", [
    (frozenset({"AAA", "PAY"}), " or on AAA and PAY"),
    (frozenset({"CCC", "AAA", "BBB"}), " or on AAA, BBB and CCC"),
    (frozenset({"PAY"}), " or on PAY"),
])
def test_05_names_are_sorted_and_joined(touched, names):
    _one(_b(book=_chb(touched)), "changed", _chg(names))


def test_05_refresh_error_clause_never_interpolates_the_raw_error_and_carries_no_stop():
    r = _b(book=_chb(frozenset({"AAA", "PAY"})), refresh_error="RuntimeError: BOOM-RAW")
    _one(r, "changed", _chg(" or on AAA and PAY", clause=_CL_REFRESH))
    assert "BOOM-RAW" not in r["lines"][0]["text"] and "RuntimeError" not in r["lines"][0]["text"]
    assert "A stop exit" not in r["lines"][0]["text"]


def test_05_outage_clause_names_the_stamp():
    _one(_b(book=_chb(frozenset({"PAY"})), outage_at=AT), "changed",
         _chg(" or on PAY", clause=_cl_outage()), frame_notices=False)


def test_05_refresh_error_clause_wins_over_the_outage_clause():
    r = _b(book=_chb(frozenset({"PAY"})), refresh_error="E", outage_at=AT)
    _one(r, "changed", _chg(" or on PAY", clause=_CL_REFRESH), frame_notices=False)


def test_05_frame_stale_clause_when_home_has_not_rebuilt_the_holdings():
    _one(_b(book=_chb(frozenset({"PAY"})), frame_stale=True), "changed",
         _chg(" or on PAY", clause=_CL_FRAME))


def test_05_an_empty_frame_after_a_liquidation_is_not_a_failure_clause():
    # frame_stale False (the app's `_portfolio_snapshot_stale` fails open on an unbuilt / empty frame)
    _one(_b(book=_chb(frozenset())), "changed", _chg(""))


def test_05_touched_none_form_and_empty_form():
    _one(_b(book=_chb(None)), "changed", _chg(" or on any single holding"))
    _one(_b(book=_chb(frozenset())), "changed", _chg(""))


# R1: the stop sentence
def test_05_r1_stop_sentence_named_when_touched_non_empty_and_frame_current():
    _one(_b(book=_chb(frozenset({"PAY"})), frame_current=True), "changed",
         _chg(" or on PAY", stop=_STOP_NAMED))


def test_05_r1_stop_sentence_for_touched_none_reads_without_the_name_clause():
    # `_filter_lists` treats None as all-touched and re-decides every stop breach
    _one(_b(book=_chb(None), frame_current=True), "changed",
         _chg(" or on any single holding", stop=_STOP_ANY))


def test_05_r1_no_stop_sentence_when_the_frame_is_not_current():
    for touched in (None, frozenset({"PAY"})):
        r = _b(book=_chb(touched), frame_current=False)
        assert "A stop exit" not in r["lines"][0]["text"]


def test_05_r1_no_stop_sentence_when_nothing_was_touched():
    r = _b(book=_chb(frozenset()), frame_current=True)
    _one(r, "changed", _chg(""))
    assert "A stop exit" not in r["lines"][0]["text"]


@pytest.mark.parametrize("book", [OFF, CUR], ids=["offline", "current-but-home-behind"])
def test_05_r1_no_stop_sentence_in_the_synthetic_precedence_3_form(book):
    r = _b(book=book, frame_current=True, stamps={"_reduce_calls": EPOCH - 1}, kept_count=5)
    assert r["state"] == "changed"
    assert "A stop exit" not in r["lines"][0]["text"]


# N1: the kept sentence
def test_05_n1_kept_sentence_only_with_a_positive_count_and_a_known_touched_set():
    r = _b(book=_chb(frozenset({"PAY"})), kept_count=3)
    _one(r, "changed", _chg(" or on PAY", kept=_KEPT))


def test_05_n1_kept_sentence_follows_the_stop_sentence():
    r = _b(book=_chb(frozenset({"PAY"})), frame_current=True, kept_count=1)
    _one(r, "changed", _chg(" or on PAY", stop=_STOP_NAMED, kept=_KEPT))


def test_05_n1_kept_sentence_with_an_empty_touched_set_and_a_positive_count():
    # touched is not None (the sector / epoch bump case): a name-level call still stands
    _one(_b(book=_chb(frozenset()), kept_count=2), "changed", _chg("", kept=_KEPT))


@pytest.mark.parametrize("junk", [None, 0, -1, "3", [], "x"])
def test_05_n1_no_kept_sentence_for_none_zero_or_junk(junk):
    r = _b(book=_chb(frozenset({"PAY"})), kept_count=junk)
    _one(r, "changed", _chg(" or on PAY"))


def test_05_n1_no_kept_sentence_when_touched_is_none_even_with_a_count():
    r = _b(book=_chb(None), kept_count=4)
    _one(r, "changed", _chg(" or on any single holding"))
    assert "still stands" not in r["lines"][0]["text"]


def test_05_n1_unread_and_refresh_error_lines_never_carry_a_kept_sentence():
    assert "still stands" not in _b(book=UNR, kept_count=4)["lines"][0]["text"]
    assert "still stands" not in _b(book=CUR, refresh_error="E", kept_count=4)["lines"][0]["text"]


# ═══ 06 offline after a trade reads as changed ═══════════════════════════════════════════════════════════
def test_06_offline_with_a_stale_home_cache_is_the_touched_none_changed_line():
    r = _b(book=OFF, stamps={"_reduce_calls": EPOCH - 1}, kept_count=5, frame_current=True)
    _one(r, "changed", _chg(" or on any single holding"))


def test_06_offline_with_nothing_stale_says_nothing():
    # keeps A6 C1a review #2: today's offline memo with no trade is not a banner
    assert _b(book=OFF, stamps=dict(_FRESH)) == NOTHING
    assert _b(book=OFF, stamps=None) == NOTHING


def test_06_a_current_memo_with_a_stale_home_cache_reads_changed_touched_none():
    # precedence (3): home_behind on a CURRENT book (any Home-produced key classifies STALE)
    r = _b(book=CUR, stamps={"_port_risk_cache": EPOCH - 1})
    _one(r, "changed", _chg(" or on any single holding"))


def test_06_an_unknown_book_with_a_stale_home_cache_reads_changed_touched_none():
    for junk in (None, "x", 5, {}, {"state": "weird"}):
        r = _b(book=junk, stamps={"_reduce_calls": EPOCH - 1})
        assert r["state"] == "changed" and r["button"] == "draw", junk
        assert r["lines"][0]["text"] == _chg(" or on any single holding"), junk


def test_06_a_non_home_stale_key_alone_never_makes_home_behind():
    r = _b(surface="ra", book=OFF, stamps={"_pi_factor_tilt_cache": EPOCH - 1})
    assert r["state"] == "caption" and r["button"] is None      # line B only


# ═══ 07 outage ═══════════════════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("surface", list(DECISION) + list(_UNKNOWN))
def test_07_outage_on_a_decision_surface(surface):
    r = _b(surface=surface, book=CUR, outage_at=AT)
    _one(r, "outage", _outage_dec(), frame_notices=False)


@pytest.mark.parametrize("surface", FIGURE)
def test_07_outage_on_a_figure_surface(surface):
    r = _b(surface=surface, book=CUR, outage_at=AT)
    _one(r, "outage", _outage_fig(), frame_notices=False)


@pytest.mark.parametrize("surface", ["ra", "acct"])
@pytest.mark.parametrize("junk", ["   ", 123])
def test_07_a_junk_stamp_reads_the_last_rebuild_form(surface, junk):
    r = _b(surface=surface, book=CUR, outage_at=junk)
    text = _outage_dec(junk) if surface == "ra" else _outage_fig(junk)
    assert r["state"] == "outage" and r["frame_notices"] is False
    assert r["lines"][0]["text"] == text
    assert r["lines"][0]["text"].startswith("⚠️ The last rebuild couldn't load market data")


@pytest.mark.parametrize("empty", [None, ""])
def test_07_an_absent_or_empty_stamp_is_no_outage(empty):
    r = _b(surface="acct", book=CUR, outage_at=empty)
    assert r == NOTHING


def test_07_outage_text_is_neutral_about_whose_rebuild():
    for surface in ("ra", "acct"):
        text = _b(surface=surface, book=CUR, outage_at=AT)["lines"][0]["text"]
        assert "Home's rebuild" not in text and "post-trade refresh" not in text
        assert text.startswith(f"⚠️ The rebuild at {AT}")


def test_07_n4_unread_book_with_an_outage_stamp_names_both_causes():
    r = _b(book=UNR, outage_at=AT)
    _one(r, "unread", _unread_outage(), frame_notices=False)


# ═══ 08 refresh error precedes outage ════════════════════════════════════════════════════════════════════
def test_08_refresh_error_precedes_outage_on_a_decision_surface():
    r = _b(surface="ra", book=CUR, refresh_error="E", outage_at=AT)
    _one(r, "refresh_error", _REFRESH_DEC, frame_notices=False)


def test_08_refresh_error_precedes_outage_on_a_figure_surface():
    r = _b(surface="acct", book=CUR, refresh_error="E", outage_at=AT)
    _one(r, "refresh_error", _REFRESH_FIG, frame_notices=False)


def test_08_refresh_error_alone_on_a_current_book_decision_surface_n6():
    r = _b(surface="wl", book=CUR, refresh_error="RuntimeError: BOOM-RAW")
    _one(r, "refresh_error", _REFRESH_DEC)
    assert "BOOM-RAW" not in r["lines"][0]["text"]


def test_08_refresh_error_on_an_offline_book_reads_precedence_4():
    _one(_b(surface="ra", book=OFF, refresh_error="E"), "refresh_error", _REFRESH_DEC)


def test_08_changed_and_unread_books_outrank_the_refresh_error_line():
    assert _b(book=UNR, refresh_error="E")["state"] == "unread"
    assert _b(book=_chb(), refresh_error="E")["state"] == "changed"


# ═══ 09 figure surfaces never state a Home decision ══════════════════════════════════════════════════════
@pytest.mark.parametrize("surface", FIGURE)
@pytest.mark.parametrize("book", [CUR, OFF, UNR, _chb(), _chb(None)], ids=["cur", "off", "unr", "chg", "chg-none"])
def test_09_a_figure_surface_never_states_a_home_decision(surface, book):
    for holdings_read in (True, False):
        r = _b(surface=surface, book=book, holdings_read=holdings_read, stamps=None)
        assert r == NOTHING, (surface, book, holdings_read)


@pytest.mark.parametrize("surface", FIGURE)
def test_09_frame_stale_line_on_a_figure_surface(surface):
    r = _b(surface=surface, book=CUR, frame_stale=True, stamps=None)
    _one(r, "frame_stale", _FRAME_FIG)


@pytest.mark.parametrize("surface", FIGURE)
def test_09_refresh_error_line_on_a_figure_surface_precedes_frame_stale(surface):
    r = _b(surface=surface, book=CUR, refresh_error="E", frame_stale=True, stamps=None)
    _one(r, "refresh_error", _REFRESH_FIG)


@pytest.mark.parametrize("surface", FIGURE)
def test_09_no_figure_line_states_a_decision(surface):
    for kw in (dict(refresh_error="E"), dict(outage_at=AT), dict(frame_stale=True),
               dict(book=_chb(), frame_stale=True, stamps=dict(_STALE))):
        r = _b(surface=surface, **kw)
        assert r["lines"], kw
        assert not any("No decision below" in t for t in _texts(r)), (surface, kw)


# ═══ 10 the caption tier on a figure page ════════════════════════════════════════════════════════════════
def test_10_pi_states_a_stale_cache_as_a_caption_with_no_button():
    stamps = dict(_FRESH, **{"_corr_df_cache": EPOCH - 1})
    r = _b(surface="pi", book=CUR, stamps=stamps)
    _one(r, "caption", ("Correlation below still describes the book from before your last trade. "
                        "Open 🏠 Home to re-check."), button=None, tone="caption")


def test_10_pi_with_the_full_stale_set_is_all_caption_tier_no_button():
    r = _b(surface="pi", book=CUR, stamps=dict(_STALE))
    assert r["state"] == "caption" and r["button"] is None
    assert [ln["tone"] for ln in r["lines"]] == ["caption"]


def test_10_the_caption_text_is_decide_stale_banner_with_its_tone():
    nf = cf.not_fresh_keys(dict(_STALE), EPOCH, cf.keys_for_surface("pi"))
    sev, msg = cf.decide_stale_banner(nf)
    r = _b(surface="pi", book=CUR, stamps=dict(_STALE))
    assert r["lines"][0]["text"] == (("⚠️ " if sev == "warn" else "") + msg)
    assert r["lines"][0]["tone"] == ("warning" if sev == "warn" else "caption")


def test_10_ph_is_a_decision_surface_so_a_stale_home_cache_states_no_decision_with_a_button():
    # HealthOtherDimensionCopy (owner 2026-12-25): 🏆 Health states the app's decisions, so a Home
    # cache behind the book is a "No decision below" line with the Refresh button, not a caption.
    assert "ph" in sw.DECISION_SURFACES and "ph" not in sw._FIGURE_SURFACES
    r = _b(surface="ph", book=CUR, stamps=dict(_FRESH, **{"_port_risk_cache": EPOCH - 1}))
    assert r["state"] == "changed" and r["button"] == "draw"
    assert "No decision below" in r["lines"][0]["text"]


# ═══ 11 line B drops the Home keys under line A ══════════════════════════════════════════════════════════
def test_11_ra_changed_book_with_everything_stale_keeps_only_the_non_home_caption():
    r = _b(surface="ra", book=_chb(), stamps=dict(_STALE))
    _shape(r)
    assert r["state"] == "changed" and r["button"] == "draw"
    assert len(r["lines"]) == 2
    assert r["lines"][0] == {"tone": "warning", "text": _chg(" or on PAY")}
    assert r["lines"][1] == {"tone": "caption", "text": (
        "Factor exposure below still describes the book from before your last trade. "
        "Open 🧩 Intelligence (reload factor exposure) to re-check.")}
    for dim in ("Reduce/Exit calls", "Portfolio risk and beta", "Home's Brief", "leverage"):
        assert dim not in r["lines"][1]["text"]


def test_11_unread_book_also_drops_the_home_keys_from_line_b():
    r = _b(surface="ra", book=UNR, stamps=dict(_STALE))
    assert r["state"] == "unread" and len(r["lines"]) == 2
    assert r["lines"][0]["text"] == _UNREAD
    assert "Factor exposure" in r["lines"][1]["text"] and "Home" not in r["lines"][1]["text"].replace(
        "Open 🧩 Intelligence", "")


def test_11_tj_keeps_its_watchlist_caption_under_a_changed_line():
    r = _b(surface="tj", book=_chb(), stamps=dict(_STALE))
    assert len(r["lines"]) == 2 and r["lines"][1]["tone"] == "caption"
    assert r["lines"][1]["text"] == ("Watchlist held-today list below still describes the book from before "
                                     "your last trade. Open 📋 Watchlist to re-check.")


def test_11_line_b_never_draws_a_button_of_its_own():
    r = _b(surface="tj", book=CUR, stamps={"_wl_held_cache": EPOCH - 1})
    assert r["state"] == "caption" and r["button"] is None and len(r["lines"]) == 1


# ═══ 12 non-Home stale only: caption, no button ══════════════════════════════════════════════════════════
def test_12_a_non_home_stale_cache_alone_is_a_caption_with_no_button():
    r = _b(surface="ra", book=CUR, stamps=dict(_FRESH, **{"_pi_factor_tilt_cache": EPOCH - 1}))
    _one(r, "caption", ("Factor exposure below still describes the book from before your last trade. "
                        "Open 🧩 Intelligence (reload factor exposure) to re-check."), button=None, tone="caption")


# ═══ 13 My Edge's own mirrors are excluded ═══════════════════════════════════════════════════════════════
_MIRRORS = {"_mirror_orphans": EPOCH - 1, "_mirror_overexp": EPOCH - 1, "_mirror_overhangs": EPOCH - 1}


def test_13_my_edge_says_nothing_about_its_own_stale_mirrors():
    assert _b(surface="me", book=CUR, stamps=dict(_FRESH, **_MIRRORS)) == NOTHING


def test_13_my_edge_under_a_changed_line_drops_the_mirror_caption():
    r = _b(surface="me", book=_chb(), stamps=dict(_FRESH, **_MIRRORS, **{"_reduce_calls": EPOCH - 1}))
    assert r["state"] == "changed" and len(r["lines"]) == 1
    assert "Investor Mirror" not in r["lines"][0]["text"]


def test_13_control_another_surface_does_state_the_mirror_caption():
    # the unknown suffix reads every registry key; no self-producer rule applies to it
    r = _b(surface="", book=CUR, stamps=dict(_FRESH, **_MIRRORS))
    _one(r, "caption", ("Investor Mirror below still describes the book from before your last trade. "
                        "Open 🎯 My Edge to re-check."), button=None, tone="caption")


def test_13_the_self_producer_map():
    assert _need("_SELF_PRODUCER") == {"me": "my_edge"}


# ═══ 14 time-context matrix (real book_state, aware America/New_York datetimes) ═══════════════════════════
def _real(memo_date, now, epoch=3, live_rows=BOOK):
    return sw.book_state(memo=_memo(date_iso=memo_date, epoch=epoch), today=now, epoch=epoch,
                         live_sig=_sig(*live_rows), reduce_state="ready", reduce_freshness=cf.FRESH,
                         brief_offline=False)


@pytest.mark.parametrize("memo_date, now", [
    ("2026-12-18", datetime(2026, 12, 19, 10, 0, tzinfo=ET)),     # Friday memo, Saturday visit
    ("2026-12-18", datetime(2026, 12, 21, 9, 0, tzinfo=ET)),      # Friday memo, Monday pre-Brief
    ("2026-12-24", datetime(2026, 12, 25, 9, 30, tzinfo=ET)),     # Christmas Eve memo, holiday visit
])
@pytest.mark.parametrize("surface", ["judge", "wl", "me", "cw"])
def test_14_weekend_and_holiday_visits_after_a_prior_day_memo_read_unread(memo_date, now, surface):
    book = _real(memo_date, now)
    assert book["state"] == sw.UNREAD                                 # control: the real core's answer
    _one(_b(surface=surface, book=book), "unread", _UNREAD)


def test_14_a_prior_day_memo_with_unreadable_holdings_suppresses_the_button():
    book = sw.book_state(memo=_memo(date_iso="2026-12-18"), today=datetime(2026, 12, 19, 10, 0, tzinfo=ET),
                         epoch=3, live_sig=None, reduce_state="ready", reduce_freshness=cf.FRESH,
                         brief_offline=False)
    r = _b(surface="an", book=book, holdings_read=False)
    _one(r, "holdings_unread", _HOLDINGS_UNREAD, button="suppress")


def test_14_after_hours_trade_logged_in_utc_next_day_is_changed_not_unread():
    # Fri 12-18 21:00 ET is already Sat 12-19 02:00 UTC: the ET date is still 12-18
    now = datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)
    live = BOOK + (_row("PAY", 7),)
    book = _real("2026-12-18", now, live_rows=live)
    assert book["state"] == sw.CHANGED and book["touched"] == frozenset({"PAY"})
    _one(_b(book=book), "changed", _chg(" or on PAY"))


def test_14_dst_day_memo_stays_current_across_the_utc_date_boundary():
    # 2027-03-14 04:30 UTC is 23:30 EST on 03-13: still the memo's ET day
    now = datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc)
    book = _real("2027-03-13", now)
    assert book["state"] == sw.CURRENT
    assert _b(book=book) == NOTHING


def test_14_a_sale_logged_a_day_late_names_the_sold_name_in_the_changed_line():
    now = datetime(2026, 12, 18, 14, 0, tzinfo=ET)
    live = tuple(r for r in BOOK if r["Ticker"] != "BBB")
    book = _real("2026-12-18", now, live_rows=live)
    assert book["state"] == sw.CHANGED and book["touched"] == frozenset({"BBB"})
    _one(_b(book=book), "changed", _chg(" or on BBB"))


# ═══ 15 phrase guard ═════════════════════════════════════════════════════════════════════════════════════
_BAN = ("$", "**", "<", ">", "SUPPRESS", " may ", "might", "out of date", "Revisit", "holdings are current",
        "post-trade refresh", "Home's rebuild", "awareness only", "informational only", "not investment advice")


def _matrix():
    books = [CUR, OFF, UNR, _chb(), _chb(None), _chb(frozenset()), _chb(frozenset({"AAA", "PAY"}))]
    for surface in ("judge", "ra", "wl", "me", "pi", "acct", "brand_new_page", ""):
        for book in books:
            for holdings_read in (True, False):
                for frame_current in (True, False):
                    for frame_stale in (True, False):
                        for refresh_error in (None, "BOOM-RAW"):
                            for outage_at in (None, AT):
                                for stamps in (dict(_FRESH), dict(_STALE)):
                                    for kept in (None, 3):
                                        yield dict(surface=surface, book=book, holdings_read=holdings_read,
                                                   frame_current=frame_current, frame_stale=frame_stale,
                                                   refresh_error=refresh_error, outage_at=outage_at,
                                                   stamps=stamps, kept_count=kept)


def test_15_phrase_guard_over_the_whole_input_matrix():
    seen = 0
    for kw in _matrix():
        r = _b(**kw)
        _shape(r)
        for text in _texts(r):
            seen += 1
            for bad in _BAN:
                assert bad not in text, (bad, text, kw["surface"])
            assert "BOOM-RAW" not in text
            digits_free = text.replace(AT, "")
            assert not re.search(r"\d", digits_free), (text, kw["surface"])
    assert seen > 100


def test_15_every_decision_line_leads_with_the_decision_or_the_cause():
    for surface in DECISION:
        for book in (UNR, _chb(), CUR):
            r = _b(surface=surface, book=book, refresh_error="E" if book is CUR else None)
            if r["lines"]:
                assert r["lines"][0]["text"].startswith("⚠️ No decision below")


# ═══ 16 never raises (N7 exception path) ═════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("junk", [None, "x", 5, [], object(), _BoomMap(), _Boom()])
def test_16_junk_inputs_never_raise(junk):
    for field in ("book", "stamps", "surface", "epoch", "kept_count", "holdings_read", "frame_current",
                  "frame_stale", "refresh_error", "outage_at"):
        r = _b(**{field: junk})
        _shape(r)


def test_16_n7_a_raising_stamps_mapping_fails_closed_to_the_generic_changed_line():
    r = _b(surface="ra", book=CUR, stamps=_BoomMap())
    _one(r, "changed", _EXC_TEXT)


@pytest.mark.parametrize("surface", DECISION)
def test_16_n7_exception_text_on_every_decision_surface(surface):
    _one(_b(surface=surface, book=CUR, stamps=_BoomMap()), "changed", _EXC_TEXT)


_FIG_EXC_TEXT = f"⚠️ The holdings below couldn't be checked against your last change. {T}"


@pytest.mark.parametrize("surface", ["pi"])      # the figure surface that reads registry keys
def test_16_review_n1_exception_text_on_a_figure_surface_states_no_home_decision(surface):
    r = _b(surface=surface, book=CUR, stamps=_BoomMap())
    _shape(r)
    assert r["lines"] == ({"tone": "warning", "text": _FIG_EXC_TEXT},)
    assert r["button"] == "draw" and r["frame_notices"] is True
    assert "No decision" not in r["lines"][0]["text"]


def test_16_a_junk_book_with_nothing_stale_does_not_invent_a_decision():
    for junk in (None, "x", 5, [], {}):
        assert _b(book=junk, stamps=dict(_FRESH))["state"] is None, junk


# ═══ 17 the button matches the in-card rule ══════════════════════════════════════════════════════════════
@pytest.mark.parametrize("surface", DECISION)
@pytest.mark.parametrize("book", [CUR, OFF, UNR, _chb(), _chb(None), _chb(frozenset())],
                         ids=["cur", "off", "unr", "chg", "chg-none", "chg-empty"])
def test_17_button_is_draw_exactly_when_the_in_card_rule_would_draw(surface, book):
    read = {"view": None, "why": None, "book": book, "partial": None}
    reason = sw.unread_reason(read)
    r = _b(surface=surface, book=book, stamps=dict(_FRESH))
    if reason is not None:
        assert r["button"] == "draw"
    else:
        assert r["button"] is None and r["state"] is None


# ═══ 18 decision / figure split ══════════════════════════════════════════════════════════════════════════
def test_18_the_split_is_the_spec_sets():
    assert _need("DECISION_SURFACES") == frozenset(DECISION)
    assert not (set(FIGURE) & sw.DECISION_SURFACES)
    registered = {s for s in cf.SURFACE_KEYS if s != "dock"}
    assert registered == set(DECISION) | set(FIGURE)


@pytest.mark.parametrize("surface", _UNKNOWN)
def test_18_an_unknown_suffix_fails_toward_the_stronger_decision_surface(surface):
    _one(_b(surface=surface, book=_chb()), "changed", _chg(" or on PAY"))


# ═══ 19 coord_freshness.decide_stale_banner is the caption tier only ═════════════════════════════════════
def test_19_leverage_caption_exact():
    sev, msg = cf.decide_stale_banner({"_leverage_cache": cf.STALE})
    assert sev == "caption"
    assert msg == ("Leverage below still describes the book from before your last trade. "
                   "Open 🏠 Home to re-check.")


def test_19_home_gate_key_keeps_the_warn_severity_but_no_suppress_clause():
    sev, msg = cf.decide_stale_banner({"_reduce_calls": cf.STALE})
    assert sev == "warn"                                   # severity tiering is kept (owner 2026-08-28)
    assert msg == ("Reduce/Exit calls below still describes the book from before your last trade. "
                   "Open 🏠 Home to re-check.")


def test_19_intelligence_remedy_names_its_own_page():
    sev, msg = cf.decide_stale_banner({"_pi_factor_tilt_cache": cf.STALE})
    assert sev == "caption"
    assert msg == ("Factor exposure below still describes the book from before your last trade. "
                   "Open 🧩 Intelligence (reload factor exposure) to re-check.")
    assert "🏠 Home" not in msg


def test_19_mixed_producers_name_both_pages_in_one_remedy():
    _, msg = cf.decide_stale_banner({"_reduce_calls": cf.STALE, "_mirror_orphans": cf.STALE})
    assert msg.endswith(" Open 🏠 Home and 🎯 My Edge to re-check.")


@pytest.mark.parametrize("stale", [{"_reduce_calls": cf.STALE}, {"_leverage_cache": cf.STALE},
                                   {"_pi_factor_tilt_cache": cf.STALE}, {"_mirror_orphans": cf.STALE}])
def test_19_no_old_phrases_survive(stale):
    _, msg = cf.decide_stale_banner(stale)
    for bad in ("SUPPRESS", "Revisit", "holdings are current", "Your holdings", "to refresh."):
        assert bad not in msg, bad


def test_19_all_fresh_or_absent_is_still_none():
    assert cf.decide_stale_banner({}) is None
    assert cf.decide_stale_banner({"_reduce_calls": cf.ABSENT}) is None


# ═══ N2 the Analysis surface keys (C4d deleted `_wl_budget_plan_cache` itself; tests/test_c4d_retired.py) ═══
def test_n2_control_the_other_analysis_keys_stay():
    for k in ("_port_risk_cache", "_reduce_calls", "_new_position_budget_cache", "_home_synth_cache",
              "_group_cap_cache"):
        assert k in cf.keys_for_surface("an"), k


# ═══ app.py wiring (20-24) ═══════════════════════════════════════════════════════════════════════════════
@lru_cache(maxsize=1)
def _src():
    return _APP.read_text(encoding="utf-8")


def _tree():
    return shared_tree(_APP)


@lru_cache(maxsize=1)
def _parents():
    m = {}
    for n in ast.walk(_tree()):
        for c in ast.iter_child_nodes(n):
            m[c] = n
    return m


def _fn(name):
    hits = [n for n in ast.walk(_tree()) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(hits) == 1, f"{name}: {len(hits)} definitions"
    return hits[0]


def _fn_src(name):
    return source_segment(_src(), _fn(name))


def _calls(node, dotted):
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and ast.unparse(n.func) == dotted]


def _banner_fn_src():
    return _fn_src("_render_portfolio_stale_banner")


# 20 the banner body ----------------------------------------------------------------------------------------
def test_20_banner_body_calls_the_pure_module_with_the_pinned_inputs():
    fn = _fn("_render_portfolio_stale_banner")
    calls = _calls(fn, "stale_withhold.banner")
    assert len(calls) == 1
    kws = {k.arg: ast.unparse(k.value) for k in calls[0].keywords}
    assert set(kws) == {"surface", "book", "holdings_read", "frame_current", "frame_stale", "refresh_error",
                        "outage_at", "stamps", "epoch", "kept_count"}
    assert kws["surface"] == "key_suffix"
    assert "_current_book_state(" in kws["book"]
    assert "_live_book_sig()" in kws["holdings_read"] and "is not None" in kws["holdings_read"]
    assert kws["frame_current"] == "_frame_current()"
    assert kws["frame_stale"] == "_portfolio_snapshot_stale()"
    assert "_home_data_outage_at" in kws["outage_at"] and "_refresh_error" in kws["refresh_error"]
    assert "_coord_stamps" in kws["stamps"] and kws["epoch"] == "_coord_epoch()"


def test_20_n1_kept_count_comes_from_the_untouched_name_count_of_the_verified_read():
    src = _banner_fn_src()
    assert "stale_withhold.kept_untouched_count(" in src and "_verified_act_today_read()" in src
    assert "dock_inputs(" not in src       # review B1: the dock's n_kept counts a traded name's re-decided stop
    kws = {k.arg: ast.unparse(k.value) for k in _calls(_fn("_render_portfolio_stale_banner"),
                                                       "stale_withhold.banner")[0].keywords}
    assert kws["kept_count"] != "None"


def test_20_banner_body_claims_or_draws_one_button_through_the_helpers():
    fn = _fn("_render_portfolio_stale_banner")
    assert len(_calls(fn, "_render_stale_refresh")) == 1
    assert len(_calls(fn, "_claim_stale_refresh")) == 1


@pytest.mark.parametrize("gone", ["decide_stale_banner", "stale_producers",
                                  "may be out of date", "pre-outage", "did not complete", "Revisit"])
def test_20_the_old_banner_decisions_and_phrases_left_the_function(gone):
    # adjacent string literals are joined first: the old text split "may be out of" / "date." across two lines
    joined = re.sub(r'"\s*\n\s*"', "", _banner_fn_src())
    assert gone not in joined


def test_20_the_old_refresh_err_local_and_its_fstring_left_the_function():
    # `_refresh_err` the local (word-bounded: the session key "_refresh_error" is still read as an input)
    assert not re.search(r"\b_refresh_err\b", _banner_fn_src())


@pytest.mark.parametrize("kept", ["MANUAL_STOPS_UNREADABLE_BANNER", "_dropped_holdings_banner_text(",
                                  "_withheld_notice_text("])
def test_20_control_the_banner_keeps_its_manual_stops_and_frame_notices(kept):
    assert kept in _banner_fn_src()


def test_20_frame_notices_are_gated_by_the_pure_flag():
    src = _banner_fn_src()
    assert "frame_notices" in src


# 21 the claim helper ----------------------------------------------------------------------------------------
def test_21_claim_helper_takes_the_slot_without_drawing_a_button():
    fn = _fn("_claim_stale_refresh")
    src = _fn_src("_claim_stale_refresh")
    assert fn.args.args == [] and fn.args.kwonlyargs == []
    assert "_sw_refresh_run" in src and "_home_dock_run_n" in src
    assert not _calls(fn, "st.button") and "st.button" not in src
    assert _fn("_render_stale_refresh").lineno < fn.lineno


# 22 the banner precedes tabs / buttons on every decision surface ---------------------------------------------
# page controls (a back button, a remove-from-list button) may sit above the banner; what may not is a tab
# body, the one Refresh slot or the holdings-earnings render, which would reorder the page's first decision
_BEFORE = ("st.tabs", "_render_stale_refresh", "_render_holdings_earnings")


def _page_if(call):
    p = _parents().get(call)
    while p is not None:
        if isinstance(p, ast.If) and isinstance(p.test, ast.Compare) and ast.unparse(p.test).startswith("page == "):
            return p
        p = _parents().get(p)
    return None


def _banner_calls(suffix):
    out = []
    for n in ast.walk(_tree()):
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "_render_portfolio_stale_banner":
            for k in n.keywords:
                if k.arg == "key_suffix" and isinstance(k.value, ast.Constant) and k.value.value == suffix:
                    out.append(n)
    return out


def _inside_with(call, page_if):
    p = _parents().get(call)
    while p is not None and p is not page_if:
        if isinstance(p, ast.With):
            return True
        p = _parents().get(p)
    return False


# "rp" (A8 C2-3) is the 📄 Full report dialog, not a page: its banner is pinned in
# test_22_rp_banner_is_the_first_thing_the_report_dialog_draws below.
@pytest.mark.parametrize("suffix", [s for s in DECISION if s != "rp"])
def test_22_the_banner_sits_at_page_level_before_any_tab_or_refresh_slot(suffix):
    calls = _banner_calls(suffix)
    assert len(calls) == 1, f"{suffix}: {len(calls)} banner calls"
    call = calls[0]
    page_if = _page_if(call)
    assert page_if is not None
    assert not _inside_with(call, page_if), f"{suffix}: the banner is inside a with-block (a tab body)"
    early = [n.lineno for stmt in page_if.body for n in ast.walk(stmt)
             if isinstance(n, ast.Call) and ast.unparse(n.func) in _BEFORE and n.lineno < call.lineno]
    assert not early, f"{suffix}: tab / Refresh-slot / holdings-earnings calls before the banner at {early}"


def test_22_rp_banner_is_the_first_thing_the_report_dialog_draws():
    calls = _banner_calls("rp")
    assert len(calls) == 1
    fn = next(n for n in _tree().body if isinstance(n, ast.FunctionDef) and n.name == "_report_dialog")
    assert any(n is calls[0] for n in ast.walk(fn))
    first = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
             and n.lineno < calls[0].lineno and ast.unparse(n.func) not in ("st.dialog",)]
    assert not first, [ast.unparse(n.func) for n in first]


def test_22_cw_banner_is_above_st_tabs_and_the_holdings_earnings_render():
    call = _banner_calls("cw")[0]
    page_if = _page_if(call)
    later = [n for stmt in page_if.body for n in ast.walk(stmt)
             if isinstance(n, ast.Call) and ast.unparse(n.func) in ("st.tabs", "_render_holdings_earnings")]
    assert later and all(c.lineno > call.lineno for c in later)


# 23 every page stating a withheld decision draws the banner with a decision suffix --------------------------
# Q8 (MacroPageProtectStandingTrim): 📅 stays a figure surface. Its only verified-read call feeds the
# per-name relay, which draws stale_withhold's own no-decision text in-line (spec v1.1 F3, §2.4; v1.2 G1).
_FIGURE_RELAY_PAGES = {"📅 Economic Calendar": ("macro_protect_relay.relay_playbooks", "ec")}


def _page_label(page_test_src):
    m = re.fullmatch(r"page == (['\"])(.*)\1", page_test_src)
    return m.group(2) if m else None


def _states_withheld(x):
    return isinstance(x, ast.Call) and (ast.unparse(x.func).startswith("stale_withhold.")
                                        or ast.unparse(x.func) in ("_verified_act_today_read",
                                                                    "_current_book_state"))


def _figure_relay_faults(label, nodes, suffixes, figure):
    """Why a page in `_FIGURE_RELAY_PAGES` breaks its exemption ([] = it holds): every
    `_verified_act_today_read()` is a direct positional argument of the named relay call, no other
    stale_withhold / `_current_book_state` call, and the banner suffixes are exactly {suffix}, a
    figure surface. A page not in the map gets no exemption."""
    if label not in _FIGURE_RELAY_PAGES:
        return ["not an exempt page"]
    relay, suffix = _FIGURE_RELAY_PAGES[label]
    faults = []
    relay_args = {id(a) for x in nodes if isinstance(x, ast.Call) and ast.unparse(x.func) == relay
                  for a in x.args}
    reads = [x for x in nodes if isinstance(x, ast.Call) and ast.unparse(x.func) == "_verified_act_today_read"]
    if not reads:
        faults.append("no verified read")
    if any(id(r) not in relay_args for r in reads):
        faults.append("a verified read outside the relay call")
    if any(_states_withheld(x) and ast.unparse(x.func) != "_verified_act_today_read" for x in nodes):
        faults.append("another stale_withhold / _current_book_state call")
    if suffixes != {suffix} or suffix not in figure:
        faults.append(f"suffixes {suffixes} are not exactly the figure surface {suffix!r}")
    return faults


def _page_parts(page):
    nodes = [x for s in page.body for x in ast.walk(s)]
    suffixes = {k.value.value for x in nodes if isinstance(x, ast.Call)
                and ast.unparse(x.func) == "_render_portfolio_stale_banner"
                for k in x.keywords if k.arg == "key_suffix" and isinstance(k.value, ast.Constant)}
    return nodes, suffixes


def test_23_every_page_that_states_a_withheld_decision_draws_a_decision_banner():
    decision = _need("DECISION_SURFACES")
    figure = _need("_FIGURE_SURFACES")
    pages = [n for n in ast.walk(_tree())
             if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
             and ast.unparse(n.test).startswith("page == ")]
    assert len(pages) >= 25
    checked = 0
    exempt_seen = set()
    for page in pages:
        if "🏠 Home" in ast.unparse(page.test):
            continue
        nodes, suffixes = _page_parts(page)
        if not any(_states_withheld(x) for x in nodes):
            continue
        label = _page_label(ast.unparse(page.test))
        if label in _FIGURE_RELAY_PAGES:
            faults = _figure_relay_faults(label, nodes, suffixes, figure)
            assert not faults, (label, faults)
            exempt_seen.add(label)
            continue
        assert suffixes and suffixes <= decision, (ast.unparse(page.test), suffixes)
        checked += 1
    assert checked >= 9
    assert exempt_seen == set(_FIGURE_RELAY_PAGES)      # the exemption names a live call, not a dead one


_EC_OK = '''
_render_portfolio_stale_banner(key_suffix="ec")
_pb_rel = macro_protect_relay.relay_playbooks(_playbooks, _verified_act_today_read())
'''


@pytest.mark.parametrize("label, src, want_ok", [
    ("📅 Economic Calendar", _EC_OK, True),
    # (i) a second verified read on 📅 outside the relay call
    ("📅 Economic Calendar", _EC_OK + "_r = _verified_act_today_read()\n", False),
    # (ii) a stale_withhold call added on 📅
    ("📅 Economic Calendar", _EC_OK + 'st.caption(stale_withhold.text("offline", ticker="T"))\n', False),
    # (iii) the same relay call on another figure page: not in the map
    ("🌐 Macro", _EC_OK.replace('"ec"', '"mc"'), False),
    # a decision-surface banner on the exempt page breaks "exactly the figure surface"
    ("📅 Economic Calendar", _EC_OK + '_render_portfolio_stale_banner(key_suffix="an")\n', False),
])
def test_23_figure_relay_exemption_is_narrow(label, src, want_ok):
    figure = _need("_FIGURE_SURFACES")
    page = ast.parse(f"if page == {label!r}:\n" + "".join(f"    {ln}\n" for ln in src.strip().splitlines())).body[0]
    nodes, suffixes = _page_parts(page)
    faults = _figure_relay_faults(_page_label(ast.unparse(page.test)), nodes, suffixes, figure)
    assert (not faults) is want_ok, faults


def test_23_control_every_decision_suffix_has_exactly_one_banner_call_site():
    for suffix in DECISION:
        assert len(_banner_calls(suffix)) == 1, suffix


# 24 Home clears the refresh error after a good build; the post-trade refresh clears the outage stamp ----------
def _is_session_key(node, key):
    return (isinstance(node, ast.Subscript) and ast.unparse(node.value) == "st.session_state"
            and isinstance(node.slice, ast.Constant) and node.slice.value == key)


def _pop_of(stmt, key):
    return (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
            and ast.unparse(stmt.value.func) == "st.session_state.pop"
            and bool(stmt.value.args) and isinstance(stmt.value.args[0], ast.Constant)
            and stmt.value.args[0].value == key)


def _clears(stmt, key):
    """A pop of the key, or an assignment of None to it."""
    if _pop_of(stmt, key):
        return True
    return (isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) and stmt.value.value is None
            and any(_is_session_key(t, key) for t in stmt.targets))


def _statement_lists(root):
    for n in ast.walk(root):
        for field in ("body", "orelse", "finalbody"):
            lst = getattr(n, field, None)
            if isinstance(lst, list) and lst and all(isinstance(s, ast.stmt) for s in lst):
                yield lst


def test_24_home_pops_the_refresh_error_beside_the_outage_pop_after_the_enriched_publish():
    src = _src()
    a = src.index("# Cache enriched port_df (with Sector) so other pages can use it")
    b = src.index("# ── Stock split detection", a)
    seg = src[a:b]
    publish = seg.index('st.session_state["_port_df_enriched"] = port_df')
    outage = seg.index('st.session_state.pop("_home_data_outage_at", None)')
    m = re.search(r'st\.session_state\.pop\(\s*["\']_refresh_error["\']|'
                  r'st\.session_state\[["\']_refresh_error["\']\]\s*=\s*None', seg)
    assert m, "Home never clears _refresh_error after a good build"
    assert publish < m.start()
    assert abs(m.start() - outage) < 400, "the refresh-error clear is not beside the outage pop"


def test_24_the_post_trade_refresh_success_path_pops_the_outage_stamp_beside_the_error_reset():
    fn = _fn("_refresh_portfolio_cache_after_trade")
    hit = None
    for lst in _statement_lists(fn):
        for s in lst:
            if (isinstance(s, ast.Assign) and isinstance(s.value, ast.Constant) and s.value.value is None
                    and any(_is_session_key(t, "_refresh_error") for t in s.targets)):
                hit = lst
    assert hit is not None, "the success-path _refresh_error = None assignment moved"
    assert any(_pop_of(s, "_home_data_outage_at") for s in hit), \
        "the success path leaves a stale _home_data_outage_at (R3)"


def test_24_control_the_outage_branch_still_stamps_the_outage_and_the_error_together():
    src = _fn_src("_refresh_portfolio_cache_after_trade")
    assert 'st.session_state["_home_data_outage_at"] = _now_et().strftime(' in src
    assert 'st.session_state["_refresh_error"] = (' in src


# ═══ review B1: kept_untouched_count counts only calls on names you did NOT trade ═══════════════════════════
def _kread(touched, active, *, state=sw.CHANGED, partial=True):
    book = {"state": state, "touched": touched, "sold": frozenset(), "built_at": "10:05"}
    p = (sw.PartialRead(kept={"active": active}, withheld=(), n_kept=len(active), n_withheld=0, book=book)
         if partial else None)
    return {"view": None, "brief": None, "why": "stale", "book": book, "partial": p}


_PAY_BREACH = {"kind": "stop_breach", "ticker": "PAY"}
_MSFT_EXIT = {"kind": "deterioration_exit", "ticker": "MSFT"}


def test_b1_a_re_decided_breach_on_a_traded_name_is_not_a_kept_call():
    n = _need("kept_untouched_count")(_kread(frozenset({"PAY"}), [_PAY_BREACH]))
    assert n == 0
    r = _b(book=_chb(frozenset({"PAY"})), kept_count=n)
    _one(r, "changed", _chg(" or on PAY"))
    assert "still stands" not in r["lines"][0]["text"]


def test_b1_an_untouched_name_call_beside_the_traded_breach_counts_once():
    n = _need("kept_untouched_count")(_kread(frozenset({"PAY"}), [_PAY_BREACH, _MSFT_EXIT]))
    assert n == 1
    _one(_b(book=_chb(frozenset({"PAY"})), kept_count=n), "changed", _chg(" or on PAY", kept=_KEPT))


def test_b1_ticker_case_is_normalised():
    assert _need("kept_untouched_count")(
        _kread(frozenset({"PAY"}), [{"kind": "stop_breach", "ticker": "pay"}])) == 0


@pytest.mark.parametrize("read", [
    _kread(frozenset({"PAY"}), [_MSFT_EXIT], state=sw.CURRENT),
    _kread(frozenset({"PAY"}), [_MSFT_EXIT], state=sw.UNREAD),
    _kread(frozenset({"PAY"}), [_MSFT_EXIT], state=sw.OFFLINE),
    _kread(frozenset({"PAY"}), [_MSFT_EXIT], partial=False),
    _kread(None, [_MSFT_EXIT]),
    None, "x", 5, {}, {"book": "x"},
], ids=["current", "unread", "offline", "no-partial", "touched-none", "none", "str", "int", "empty", "bad-book"])
def test_b1_none_unless_a_changed_book_with_a_partial_and_known_touched(read):
    assert _need("kept_untouched_count")(read) is None


def test_b1_junk_active_list_never_raises():
    f = _need("kept_untouched_count")
    r = _kread(frozenset({"PAY"}), [_MSFT_EXIT])
    r["partial"].kept["active"] = "x"
    assert f(r) is None
    r["partial"].kept["active"] = [None, 5, {"ticker": None}, _MSFT_EXIT]
    assert f(r) == 1

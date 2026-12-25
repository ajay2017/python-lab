"""A6 C10b (lead, failing first; spec c:/tmp/a6_handoff/a6_c10_spec.md §1 item f, §3 items 5-10,
§4 groups 14-16): 🧾 Summary states a withheld decision once. Two pure helpers in `stale_withhold`:
`summary_reduce_line(act, rv)` (the reduce/exit line under the Act Today strip, None when the strip
already stated "No decision" for the book) and `summary_card_reason(mode, kept=False)` (the short
reason a pointer card gives under its "No decision" heading, built from the same `_WHY_*` clauses
as `stale_withhold.text`).

Group 14 / 15 are pure. Group 16 reads app.py as TEXT (never `ast.parse` on app.py: a repo guard
fails it) and turns green only after the app.py leg of C10b is built; groups 14 / 15 turn green
once the two helpers exist."""
import pathlib
import re

import pytest

from stock_analyzer import stale_withhold as sw

_APP = pathlib.Path(__file__).resolve().parents[1] / "app.py"
_BAD_CHARS = re.compile(r"[$<>\d]|\*\*")


# ── fixtures built from the real producers ───────────────────────────────────

def _book(state, touched=frozenset({"BBB"}), sold=frozenset()):
    if state == sw.CURRENT:
        touched, sold = frozenset(), frozenset()
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


def _view(active=()):
    return {"state": "ok", "active": list(active), "n_active": len(active)}


def _read(state):
    """A verified-act-today read of the given book state (the shape `summary_act` reads)."""
    view = _view([{"kind": "stop_breach", "ticker": "AAA"}]) if state == sw.CURRENT else None
    return {"view": view, "brief": None, "why": None, "book": _book(state), "partial": None}


_ACT_FOR_MODE = {
    "normal": lambda: sw.summary_act(_read(sw.CURRENT)),
    "changed": lambda: sw.summary_act(_read(sw.CHANGED)),
    "unread": lambda: sw.summary_act(_read(sw.UNREAD)),
    "offline": lambda: sw.summary_act(_read(sw.OFFLINE)),
}


def _act(mode):
    out = _ACT_FOR_MODE[mode]()
    assert out["mode"] == mode          # the fixture really is that mode
    return out


def _rv(state):
    """A real `reduce_view` of the given book state (an empty reduce cache, the minimal valid one)."""
    out = sw.reduce_view({}, _book(state))
    assert out["state"] == state        # the fixture really is that state
    return out


_MODES = ("normal", "changed", "unread", "offline")
_STATES = (sw.CURRENT, sw.CHANGED, sw.UNREAD, sw.OFFLINE)
_JUNK = (None, 7, [], "x", {}, {"mode": object()}, {"state": object()}, object())


# ── 14 summary_reduce_line ───────────────────────────────────────────────────

@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("state", _STATES)
def test_reduce_line_matrix_hides_only_when_the_strip_already_said_no_decision(mode, state):
    act, rv = _act(mode), _rv(state)
    out = sw.summary_reduce_line(act, rv)
    if mode != "normal" and state != sw.CURRENT:
        assert out is None
    else:
        assert out == rv["text"]        # a CURRENT rv has no text, so None


@pytest.mark.parametrize("state", (sw.CHANGED, sw.UNREAD, sw.OFFLINE))
def test_reduce_line_shows_the_rv_text_when_the_strip_is_normal(state):
    rv = _rv(state)
    assert isinstance(rv["text"], str) and rv["text"]
    assert sw.summary_reduce_line(_act("normal"), rv) == rv["text"]


@pytest.mark.parametrize("mode", _MODES)
def test_reduce_line_is_none_for_a_current_rv_whatever_the_strip(mode):
    assert sw.summary_reduce_line(_act(mode), _rv(sw.CURRENT)) is None


@pytest.mark.parametrize("act", _JUNK)
@pytest.mark.parametrize("state", (sw.CHANGED, sw.UNREAD, sw.OFFLINE))
def test_reduce_line_with_a_junk_act_fails_loud_and_shows_the_rv_text(act, state):
    rv = _rv(state)
    assert sw.summary_reduce_line(act, rv) == rv["text"]


@pytest.mark.parametrize("rv", (None, 7, [], "x", {}, {"state": "changed"}, {"text": ""},
                                {"text": 5}, {"text": None}, {"text": object()}))
@pytest.mark.parametrize("mode", _MODES)
def test_reduce_line_with_a_junk_rv_reads_none(mode, rv):
    assert sw.summary_reduce_line(_act(mode), rv) is None


@pytest.mark.parametrize("act", _JUNK)
@pytest.mark.parametrize("rv", _JUNK)
def test_reduce_line_never_raises_on_junk(act, rv):
    out = sw.summary_reduce_line(act, rv)
    assert out is None or isinstance(out, str)


# ── 15 summary_card_reason ───────────────────────────────────────────────────

def test_card_reason_changed_exact():
    assert sw.summary_card_reason("changed") == sw._WHY_CHANGED


def test_card_reason_changed_kept_exact():
    assert (sw.summary_card_reason("changed", kept=True)
            == f"No decision on anything else: {sw._WHY_CHANGED}.")


def test_card_reason_unread_exact():
    assert sw.summary_card_reason("unread") == sw._WHY_UNREAD


@pytest.mark.parametrize("mode", ("offline", "normal", None, 7, "x", "", [], {}, object()))
def test_card_reason_everything_else_reads_offline(mode):
    assert sw.summary_card_reason(mode) == sw._WHY_OFFLINE


@pytest.mark.parametrize("mode", ("unread", "offline", "normal", None))
def test_card_reason_kept_only_changes_the_changed_mode(mode):
    assert sw.summary_card_reason(mode, kept=True) == sw.summary_card_reason(mode)


@pytest.mark.parametrize("mode, reason", [("changed", "changed"), ("unread", "unread"),
                                          ("offline", "offline")])
def test_card_reason_is_a_substring_of_the_matching_text(mode, reason):
    assert sw.summary_card_reason(mode) in sw.text(reason, noun="reduce/exit")
    assert sw.summary_card_reason(mode) in sw.text(reason)


def test_card_reason_kept_is_a_substring_of_the_strip_line():
    p = sw.PartialRead(kept=_view([{"kind": "deterioration_exit", "ticker": "AAA"}]),
                       withheld=(), n_kept=1, n_withheld=0, book=_book(sw.CHANGED))
    read = {"view": None, "brief": None, "why": None, "book": _book(sw.CHANGED), "partial": p}
    assert sw.summary_card_reason("changed", kept=True) in sw.summary_act(read)["line"]


@pytest.mark.parametrize("mode", ("changed", "unread", "offline", "normal", None, 7, "x"))
@pytest.mark.parametrize("kept", (False, True))
def test_card_reason_phrase_guard(mode, kept):
    out = sw.summary_card_reason(mode, kept=kept)
    assert isinstance(out, str) and out
    assert not _BAD_CHARS.search(out), out


@pytest.mark.parametrize("mode", _JUNK)
@pytest.mark.parametrize("kept", (False, True, None, 7, [], object()))
def test_card_reason_never_raises_on_junk(mode, kept):
    out = sw.summary_card_reason(mode, kept=kept)
    assert isinstance(out, str) and out
    assert not _BAD_CHARS.search(out), out


# ── 16 Summary wiring (app.py source text; green only after the app.py leg of C10b) ──

def _src() -> str:
    return _APP.read_text(encoding="utf-8")


def _between(src: str, start: str, end: str) -> str:
    assert src.count(start) == 1, f"marker {start!r} must appear exactly once"
    i = src.index(start)
    j = src.index(end, i + len(start))
    return src[i:j]


def _summary_page() -> str:
    src = _src()
    start = 'elif page == "🧾 Summary":'
    assert src.count(start) == 1
    i = src.index(start)
    nxt = re.search(r"^elif page ==", src[i + len(start):], re.M)
    assert nxt, "no page branch follows the Summary page"
    return src[i:i + len(start) + nxt.start()]


def _risk_card() -> str:
    return _between(_src(), 'key="sm_ph_risk"', 'key="sm_ph_thesis"')


def _div_card() -> str:
    return _between(_src(), 'key="sm_ph_div"', 'key="sm_ph_veto"')


def _veto_card() -> str:
    return _between(_src(), 'key="sm_ph_veto"', "ZONE 5")


def test_markers_exist_once_and_in_order():
    src = _src()
    marks = ['elif page == "🧾 Summary":', 'key="sm_ph_risk"', 'key="sm_ph_thesis"',
             'key="sm_ph_div"', 'key="sm_ph_veto"', "ZONE 5"]
    pos = []
    for m in marks:
        assert src.count(m) == 1, m
        pos.append(src.index(m))
    assert pos == sorted(pos)


def test_summary_page_has_one_reduce_line_call_after_reduce_view_before_elsewhere():
    seg = _summary_page()
    call = "stale_withhold.summary_reduce_line(_sm_act, _sm_rv)"
    assert seg.count(call) == 1
    assert seg.index("_sm_rv = stale_withhold.reduce_view(") < seg.index(call)
    assert seg.index(call) < seg.index("🧭 Elsewhere in DRISHTA")


@pytest.mark.parametrize("old", ['st.caption("⚪ " + _sm_rv["text"])', 'st.warning(_sm_rv["text"])'])
def test_summary_page_no_longer_prints_the_rv_text_directly(old):
    assert old not in _summary_page()


@pytest.mark.parametrize("gone", [
    "Not computed", "Needs today's Brief", "Today's Brief failed to build",
    '_sm_act["line"]', "your holdings changed after",
])
def test_risk_posture_card_drops_the_old_wording(gone):
    assert gone not in _risk_card()


@pytest.mark.parametrize("want", [
    'summary_card_reason(_sm_act["mode"])',
    'summary_card_reason("changed", kept=True)',
    "summary_card_reason('changed')",
])
def test_risk_posture_card_uses_the_one_source(want):
    assert want in _risk_card()


def test_diversification_card_drops_the_needs_brief_literal():
    assert "Needs today's Brief" not in _div_card()


@pytest.mark.parametrize("gone", ['_sm_rv["text"]', ">Not checked<"])
def test_active_vetoes_card_drops_the_old_wording(gone):
    assert gone not in _veto_card()


def test_active_vetoes_card_uses_the_one_source():
    assert 'summary_card_reason(_sm_rv["state"])' in _veto_card()


# ── C10b review blocker: an UNREAD book over a never-published `_reduce_calls` ───────────────

@pytest.mark.parametrize("cache", [None, "x", 7, []])
def test_unread_book_over_an_unpublished_cache_reads_unread_not_offline(cache):
    """Summary opened mid first Home build (or after a trade before Home): `_reduce_calls` was
    never published (None) and `book_state` reads UNREAD. The vetoes card must say "Home hasn't
    checked", the strip's cause, never "Act Today couldn't be built"."""
    rv = sw.reduce_view(cache, _book(sw.UNREAD))
    assert rv["state"] == sw.UNREAD and rv["calls"] is None
    assert rv["text"] == sw.text("unread", noun="reduce/exit")
    assert sw.summary_card_reason(rv["state"]) == sw._WHY_UNREAD
    assert sw.summary_card_reason(rv["state"]) == sw.summary_card_reason(_act("unread")["mode"])


@pytest.mark.parametrize("state", [sw.CURRENT, sw.CHANGED, sw.OFFLINE])
def test_a_known_book_over_an_unpublished_cache_still_reads_offline(state):
    """Only UNREAD moved ahead of the cache check: a CURRENT / CHANGED / OFFLINE book over a
    cache that is not a dict stays offline (no producer failure is hidden)."""
    rv = sw.reduce_view(None, _book(state))
    assert rv["state"] == sw.OFFLINE and rv["calls"] is None


def test_opp_reduce_follows_the_unread_ordering():
    """`opp_reduce` (🥧 Portfolio Overview news opportunities) shares `reduce_view`: on an UNREAD
    book with no cache it offers Refresh with the unread text."""
    out = sw.opp_reduce(None, _book(sw.UNREAD))
    assert out["refresh"] is True and out["tickers"] == set()

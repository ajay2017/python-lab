"""A6 C8b (lead, failing first; spec c:/tmp/a6_handoff/a6_c8_spec.md §4-7 + adversarial pass, owner Q2 as
recommended 2026-12-24): 🎯 My Edge's Orphan Conviction, the 🔗 Risk Analysis sector Hard Cap card and the 🧾
Summary Portfolio Thesis state the decision that stands after a trade.

- `orphan_add`: on a CURRENT book whose Act Today was read, the reduce calls that exclude names and the one
  line "No add from this tab: an add is 🏠 Home → Grow Today's call." (owner Q2(a)); otherwise no calls (the
  whole add list is withheld, no names listed) and "No add decision: …".
- `risk_sector_card`: the card's own trim size is Home's pre-trade cache, so off a read CURRENT book it is
  withheld as "No {sector} trim decision: …".
- `thesis_view`: the standing view is shown only on a read CURRENT book; else "No portfolio thesis decision: …".
- Fail closed when Act Today couldn't be built, even with no trade (owner Q2(b))."""
import pathlib
import re

import pytest

from stock_analyzer import act_sell_cover
from stock_analyzer import stale_withhold as sw
from tests.test_a6_c5_signals import _changed, _cur, _view
from tests.test_stale_withhold_c1b import _act, _book

_APP = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_REFRESH = "🔄 Refresh from Home."
_BAD = re.compile(r"\$|\*\*|\d")
_ORPHAN_CURRENT = "No add from this tab: an add is 🏠 Home → Grow Today's call."


def _cur_read():
    return _cur(_view(_act("deterioration_exit", "AAA")))


def _unread():
    return {"view": None, "why": "stale", "book": _book(sw.UNREAD, None, None), "partial": None}


def _offline():
    return {"view": None, "why": "offline", "book": _book(sw.OFFLINE, None, None), "partial": None}


def _cur_no_view():
    return _cur(None, why="offline")


_GARBAGE = [None, "x", {}, 7, {"book": "x"}, {"book": {"state": "weird"}}]


# ── orphan_add ───────────────────────────────────────────────────────────────

def test_orphan_add_current_keeps_the_calls_as_a_copy():
    calls = {"AAA": {"kind": "deterioration_exit"}}
    o = sw.orphan_add(_cur_read(), calls)
    assert o == {"calls": calls, "line": _ORPHAN_CURRENT, "refresh": False}
    assert o["calls"] is not calls
    assert sw.orphan_add(_cur_read(), {}) == {"calls": {}, "line": _ORPHAN_CURRENT, "refresh": False}


@pytest.mark.parametrize("read", [_cur_no_view(), _offline()] + _GARBAGE)
def test_orphan_add_offline_and_unknown_fail_closed(read):
    assert sw.orphan_add(read, {"AAA": {}}) == {
        "calls": None, "line": sw.text("offline", noun="add"), "refresh": False}


def test_orphan_add_current_with_an_unread_cache_is_offline():
    assert sw.orphan_add(_cur_read(), None) == {
        "calls": None, "line": sw.text("offline", noun="add"), "refresh": False}


def test_orphan_add_changed_withholds_the_whole_list_even_with_kept_calls():
    o = sw.orphan_add(_changed(), {"AAA": {"kind": "deterioration_exit"}})
    assert o == {"calls": None, "line": sw.text("changed", noun="add"), "refresh": True}
    u = sw.orphan_add(_unread(), {})
    assert u == {"calls": None, "line": sw.text("unread", noun="add"), "refresh": True}


# ── risk_sector_card ─────────────────────────────────────────────────────────

def test_risk_sector_card_current_passes_the_cover():
    read = _cur_read()
    r = sw.risk_sector_card(read, "Technology")
    assert r == {"withheld": False, "cover": act_sell_cover.view_sell_cover(read["view"]),
                 "text": None, "refresh": False}


def test_risk_sector_card_changed_unread_offline():
    c = sw.risk_sector_card(_changed(), "Technology")
    assert c["withheld"] is True and c["cover"] is None and c["refresh"] is True
    assert c["text"] == sw.text("changed", noun="Technology trim")
    assert c["text"].startswith("No Technology trim decision: your holdings or sectors changed")
    u = sw.risk_sector_card(_unread(), "Technology")
    assert u["withheld"] is True and u["text"] == sw.text("unread", noun="Technology trim")
    assert u["refresh"] is True
    for read in [_cur_no_view(), _offline()] + _GARBAGE:
        o = sw.risk_sector_card(read, "Technology")
        assert o == {"withheld": True, "cover": None,
                     "text": sw.text("offline", noun="Technology trim"), "refresh": False}


@pytest.mark.parametrize("sector", [None, "", "   "])
def test_risk_sector_card_blank_sector_reads_sector_trim(sector):
    c = sw.risk_sector_card(_changed(), sector)
    assert c["text"].startswith("No sector trim decision")


# ── thesis_view ──────────────────────────────────────────────────────────────

def test_thesis_view_current_shows_with_a_copy():
    calls = {"AAA": {}}
    t = sw.thesis_view(_cur_read(), calls)
    assert t == {"show": True, "reduce_calls": calls, "line": None, "refresh": False}
    assert t["reduce_calls"] is not calls
    assert sw.thesis_view(_cur_read(), None) == {"show": True, "reduce_calls": None, "line": None,
                                                 "refresh": False}


def test_thesis_view_off_current():
    c = sw.thesis_view(_changed(), {"AAA": {}})
    assert c == {"show": False, "reduce_calls": None,
                 "line": sw.text("changed", noun="portfolio thesis"), "refresh": True}
    assert c["line"].startswith("No portfolio thesis decision")
    u = sw.thesis_view(_unread(), {})
    assert u == {"show": False, "reduce_calls": None,
                 "line": sw.text("unread", noun="portfolio thesis"), "refresh": True}
    for read in [_cur_no_view(), _offline()] + _GARBAGE:
        assert sw.thesis_view(read, {}) == {"show": False, "reduce_calls": None,
                                            "line": sw.text("offline", noun="portfolio thesis"),
                                            "refresh": False}


# ── invariants ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("read", [_cur_read(), _changed(), _changed(touched=None, sold=None), _unread(),
                                  _offline(), _cur_no_view()] + _GARBAGE)
@pytest.mark.parametrize("calls", [None, {}, {"AAA": {}}, "x"])
def test_texts_count_free_refresh_matches_never_raises(read, calls):
    for out, key in ((sw.orphan_add(read, calls), "line"),
                     (sw.risk_sector_card(read, "Tech"), "text"),
                     (sw.thesis_view(read, calls), "line")):
        s = out[key]
        if s is not None:
            assert not _BAD.search(s), s
        assert out["refresh"] is (isinstance(s, str) and _REFRESH in s)


# ── wiring ───────────────────────────────────────────────────────────────────

def _src():
    return _APP.read_text(encoding="utf-8")


def test_my_edge_wiring():
    src = _src()
    for gone in ("_mi_reduce_verified", "Reduce/Exit cross-check unavailable",
                 "Reduce/Exit status is unverified", "sizing opportunity — add shares"):
        assert gone not in src, gone
    assert src.count("stale_withhold.orphan_add(") == 2
    assert src.count("_me_sw_read = _verified_act_today_read()") == 1
    assert src.index("_me_sw_read = _verified_act_today_read()") < src.index("_mi_pub_port =")
    assert '_render_stale_refresh("me_orphan")' in src
    # adversarial #4: off CURRENT no names are listed (`calls` None would make every orphan actionable)
    assert 'if _mi_oa["calls"] is not None' in src
    assert 'if _mi_oa_pub["calls"] is not None' in src
    gate = src.index('if _mi_oa["calls"] is not None:')
    assert "_mi_orphans, _mi_orphans_suppressed = [], []" in src[gate:gate + 400]
    # review: a withheld list has no count ("(0)" reads as checked and empty)
    assert '"**🌱 Orphan Conviction**" if _mi_oa["calls"] is None' in src


def test_risk_sector_card_wiring():
    src = _src()
    assert "_verified_act_today_sell_cover())" not in src
    assert 'stale_withhold.risk_sector_card(_ra_read, _rec.get("sector"))' in src
    assert 'sector_cap_cover.risk_analysis_line(_rec, _ra_sec["cover"])' in src
    loop = src.index("for _rec_i, _rec in enumerate(_sorted_recs):")
    reset = src.index("_ra_sec = None", loop)
    assert reset < src.index('stale_withhold.risk_sector_card(_ra_read', loop)
    # RiskAdvisorElevatedVsRoom C3: the same branch also renders the "Buys Held, No Trim" card's line
    el = src.index('elif _rtype == "sector_concentration" and _ra_sec is not None and '
                   '(_ra_sec["withheld"] or _ra_snt is not None):')
    btn = src.index('_render_stale_refresh("ra_sec_unread")', el)
    assert "not _ra_refresh_drawn" in src[el:btn]
    # Escaped inline inside the f-string, so the antipattern gate credits it.
    assert "{_safe_html(_ra_sec['text'])}</span></div>" in src[el:btn]
    # the new elif sits after the single-name branch and before the final else
    single = src.index('elif _rtype == "single_name_concentration":', loop)
    assert single < el < src.index("\n                        else:\n", el)
    # the three captions (cover line, unscored note, unpriced note) render only when not withheld
    keep = src.index('if not _ra_sec["withheld"] and _ra_snt is None:', loop)
    end = src.index("# A4 C1: the beta card's strings", keep)
    for cap in ("sector_cap_cover.risk_analysis_line(_rec, _ra_sec[\"cover\"])",
                '_rec.get("trim_unscored_note")', "sector_unpriced.sell_card_note("):
        assert keep < src.index(cap, keep) < end, cap


def test_summary_thesis_wiring():
    src = _src()
    assert "_pth_reduce_verified" not in src
    assert "stale_withhold.thesis_view(_sm_read," in src
    gate = src.index('if not _pth_tv["show"]:')
    assert gate < src.index("st.expander(_pth_headline")
    assert '_render_stale_refresh("summary_thesis")' in src[gate:src.index("st.expander(_pth_headline")]
    save = src.index("db.save_portfolio_thesis(_pth_this_week)")
    assert "stale_withhold.CURRENT" in src[save - 600:save]
    # review: never persist a standing view this screen withholds
    assert 'and _pth_tv["show"]):' in src[save - 300:save]
    assert 'elif (_pth_tv["show"] and _pth_this_week is not None' in src
    # review: no Home Brief this session -> the withheld line replaces "composing…"
    no_brief = src.index("_pth_tv0 = stale_withhold.thesis_view(_sm_read, None)")
    assert "_sm_thesis_slot.container(border=True)" in src[no_brief:no_brief + 400]


def test_thesis_view_unread_with_no_cache_withholds_with_refresh():
    from tests.test_a6_c5_signals import _changed as _ch
    tv = sw.thesis_view(_ch(), None)
    assert tv["show"] is False and tv["refresh"] is True
    assert tv["line"].startswith("No portfolio thesis decision")

"""B1 C6 (docs/plans/b1-conditional-exit.md, row RaSectorCapCoverParity): the 🔗 Risk Analysis
Risk Action Plan's sector Hard Cap card says what today's Act Today call already sells of
that sector, the same decision (`sector_cap_cover.decide`) 🏠 Home's card renders. The raw
risk_advisor rec carries the fields the Brief copies onto its flag, so `decide` takes it
as-is; `sector_cap_cover.risk_analysis_line` is the pure wrapper (state + text) app.py renders.
Cover None (Home not built / stale / an earlier ET day) -> the `risk_sector` unverified caption.
A watch-the-close (conditional) stop member is never netted (B1 C3a, `act_sell_cover`)."""
import copy
import math
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import act_sell_mention as asm
from stock_analyzer import daily_briefing as db
from stock_analyzer import sector_cap_cover as scc
from stock_analyzer import sector_trim_size as sts
from stock_analyzer.constants import SECTOR_ELEVATED
from stock_analyzer import stop_breach_timing as sbt
from stock_analyzer.market_time import ET
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_APP = _ROOT / "app.py"
TODAY = date(2026, 12, 14)


def _rec(**kw):
    """A raw `sector_concentration` risk_advisor rec (the fields concentration_recs writes):
    S = 40,000 of a 100,000 book."""
    sv = kw.pop("sector_value", 40_000.0)
    basis = kw.pop("trim_basis", "cash_equity")
    denom = kw.pop("trim_target_denom", 100_000.0)
    x = sts.cash_trim_dollars(sv, denom, SECTOR_ELEVATED, denom_shrinks=(basis != "cash_net_capital"))
    r = {
        "priority": "HIGH", "type": "sector_concentration", "title": "Tech 40.0% — Hard Cap Breach",
        "problem": "Tech 40%", "recommendation": "Trim Tech.", "sector": "Tech",
        "root_tickers": [{"ticker": "AAA"}],
        "sector_members": [
            {"ticker": "AAA", "market_value": 20_000.0},
            {"ticker": "BBB", "market_value": 10_000.0},
            {"ticker": "CCC", "market_value": 5_000.0},
        ],
        "trim_candidates": [
            {"ticker": "AAA", "score": 40.0, "weight": 20.0, "pnl_pct": 1.0,
             "market_value": 20_000.0, "price": 100.0},
            {"ticker": "BBB", "score": 50.0, "weight": 10.0, "pnl_pct": -2.0,
             "market_value": 10_000.0, "price": 50.0},
        ],
        "trim_excluded_recent": [{"ticker": "CCC", "score": 60.0, "weight": 5.0,
                                  "market_value": 5_000.0}],
        "trim_unscored": [], "trim_unscored_note": None,
        "redeploy_sectors": [{"sector": "Energy", "weight": 3.0}],
        "trim_target_pp": round(x / denom * 100.0, 1), "trim_target_dollar": math.ceil(x),
        "trim_target_denom": denom, "sector_value": sv, "trim_basis": basis,
    }
    r.update(kw)
    return r


def _brief_flag(rec):
    """The flag the REAL Brief code path builds from the rec (daily_briefing._act_today)."""
    port = make_port_df([{"ticker": "AAA", "score": 80.0, "weight": 20.0},
                         {"ticker": "BBB", "score": 80.0, "weight": 10.0}])
    act = db._act_today(port, [], [copy.deepcopy(rec)], [], [], TODAY)
    cards = [a for a in act if a["kind"] == "risk"]
    assert len(cards) == 1
    return cards[0]["risk_flags"][0]


def _exit(t):
    return {t: {"exit": True, "shares": None}}


def _sell(t, shares=5):
    return {t: {"exit": False, "shares": shares}}


def _view(items):
    return {"state": "act", "active": list(items)}


def _stop(ticker="AAA", timing=None):
    it = {"kind": "stop_breach", "ticker": ticker}
    if timing is not None:
        it["breach_timing"] = timing
    return it


# -- 1. the raw rec and the Brief flag built from it give the same decision --------------

_COVERS = {
    "full exit": _exit("AAA"),
    "partial sell": _sell("BBB"),
    "exit + partial": {**_exit("AAA"), **_sell("BBB")},
    "outside only": _exit("ZZZ"),
    "nothing sold": {},
    "covers whole sector": {**_exit("AAA"), **_exit("BBB"), **_exit("CCC")},
}


@pytest.mark.parametrize("name", list(_COVERS))
def test_raw_rec_decides_the_same_as_the_brief_flag(name):
    rec = _rec()
    flag = _brief_flag(rec)
    cover = _COVERS[name]
    assert scc.decide(rec, cover) == scc.decide(flag, cover)


@pytest.mark.parametrize("basis", ["cash_equity", "cash_net_capital"])
def test_raw_rec_equals_flag_on_both_bases(basis):
    rec = _rec(trim_basis=basis)
    assert scc.decide(rec, _exit("AAA")) == scc.decide(_brief_flag(rec), _exit("AAA"))


def test_every_field_the_brief_copies_is_written_by_concentration_recs():
    """The claim 'the raw rec carries the fields the Brief copies' pinned at both ends."""
    src_db = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    start = src_db.index('if rec.get("type") == "sector_concentration":')
    seg = src_db[start:src_db.index("items.append({", start)]
    copied = set(re.findall(r'rec\.get\("([a-z_]+)"', seg))
    assert {"sector", "sector_members", "trim_candidates", "trim_excluded_recent",
            "trim_target_pp", "trim_target_dollar", "trim_target_denom", "sector_value",
            "trim_basis"} <= copied
    src_cr = (_ROOT / "stock_analyzer" / "concentration_recs.py").read_text(encoding="utf-8")
    for key in copied:
        assert re.search(rf'"{key}"\s*:', src_cr), key


def test_missing_sector_members_falls_back_to_candidates_and_held_back():
    rec = _rec()
    del rec["sector_members"]
    d = scc.decide(rec, _exit("CCC"))     # CCC is only in trim_excluded_recent
    assert d["exited"] == ["CCC"] and d["line"]
    d2 = scc.decide(rec, _exit("AAA"))    # AAA is only in trim_candidates
    assert d2["exited"] == ["AAA"] and d2["netted"] is True


def test_missing_sector_value_or_basis_says_sized_before_the_sale():
    for drop in ("sector_value", "trim_basis"):
        rec = _rec()
        rec[drop] = None
        d = scc.decide(rec, _exit("AAA"))
        assert d["netted"] is False and d["exited"] == ["AAA"]
        assert "was sized before that sale" in d["line"]
        assert d["net_target_dollar"] == rec["trim_target_dollar"]
        out = scc.risk_analysis_line(rec, _exit("AAA"))
        assert out == {"state": "line",
                       "text": scc.decide(rec, _exit("AAA"), surface="risk_analysis")["line"]}


# -- 2. the wrapper: line / none / unverified -----------------------------------------------

def test_line_state_carries_decides_line_verbatim():
    rec = _rec()
    cover = _exit("AAA")
    out = scc.risk_analysis_line(rec, cover)
    assert out["state"] == "line"
    assert out["text"] == scc.decide(rec, cover, surface="risk_analysis")["line"]
    assert "$" not in out["text"] and "**" not in out["text"]


def test_nothing_sold_is_state_none_not_unverified():
    out = scc.risk_analysis_line(_rec(), {})
    assert out == {"state": "none", "text": None}


def test_cover_none_is_unverified_with_the_risk_sector_caption():
    out = scc.risk_analysis_line(_rec(), None)
    assert out["state"] == "unverified"
    assert out["text"] == asm.unverified_caption("risk_sector", "Tech")


def test_a_non_dict_rec_or_missing_sector_never_raises():
    assert scc.risk_analysis_line(None, {})["state"] == "none"
    out = scc.risk_analysis_line({}, None)
    assert out["state"] == "unverified" and "for the sector trim" in out["text"]


# -- 3. the exact caption text -------------------------------------------------------------

def test_risk_sector_caption_exact_text():
    assert asm.unverified_caption("risk_sector", "Tech") == (
        "⚠️ Today's Act Today sales weren't checked for the Tech trim "
        "(🏠 Home's Act Today isn't available for the current book: not built yet, failed, "
        "out of date, or built on an earlier day), so it is sized before any same-day sale; "
        "open 🏠 Home first.")


def test_risk_sector_caption_names_the_sector_as_written_and_defaults():
    assert "for the Consumer Cyclical trim" in asm.unverified_caption(
        "risk_sector", "  Consumer Cyclical ")
    assert "for the sector trim" in asm.unverified_caption("risk_sector")
    assert "for the sector trim" in asm.unverified_caption("risk_sector", "   ")


def test_the_risk_caption_is_unchanged():
    cap = asm.unverified_caption("risk", "snow")
    assert cap.endswith("so it may repeat a sell Act Today already sizes for SNOW.")


# -- 4. a conditional (watch-the-close) member is not netted, a definite one is ------------

def _timing(code):
    """Tue 2026-12-15 10:30 ET, last session 12-14: a close above the stop is a watch-the-close
    breach (conditional), a close below it a definite sale."""
    return sbt.decide(
        datetime(2026, 12, 15, 10, 30, tzinfo=ET), stop=100.0,
        last_close=105.0 if code == "watch" else 99.0, last_session="2026-12-14",
        stop_type="Auto", auto_stop=100.0, stop_since="2026-01-05")


def test_a_conditional_stop_member_is_not_netted_on_the_risk_analysis_path():
    rec = _rec()
    cover = asc.view_sell_cover(_view([_stop("AAA", _timing("watch"))]))
    assert cover == {}
    assert scc.risk_analysis_line(rec, cover) == {"state": "none", "text": None}


def test_a_definite_stop_member_is_netted_on_the_risk_analysis_path():
    rec = _rec()
    cover = asc.view_sell_cover(_view([_stop("AAA", _timing("sell"))]))
    out = scc.risk_analysis_line(rec, cover)
    assert out["state"] == "line"
    assert scc.decide(rec, cover)["netted"] is True
    assert "AAA" in out["text"]


# -- 5. wiring: both ends --------------------------------------------------------------------

def _risk_plan_segment():
    src = _APP.read_text(encoding="utf-8")
    start = src.index('if _rtype == "sector_concentration":')
    return src[start:src.index("_left, _right = st.columns([1, 1])", start)]


def test_risk_analysis_sector_card_renders_the_cover_line_or_the_unverified_caption():
    seg = _risk_plan_segment()
    assert "sector_cap_cover.risk_analysis_line(" in seg
    # A6 C8b: the cover is the page's verified read's, through `stale_withhold.risk_sector_card`
    # (it was its own `_verified_act_today_sell_cover()` call)
    assert 'stale_withhold.risk_sector_card(_ra_read, _rec.get("sector"))' in seg
    assert '_ra_sec["cover"]' in seg
    # the unverified caption comes back as the wrapper's text and is rendered, never dropped
    assert '["state"] in ("unverified", "line")' in seg
    assert 'st.caption(_ra_sc["text"])' in seg
    # plain text into st.caption (not an HTML sink), before the unscored note
    assert seg.index("risk_analysis_line(") < seg.index("trim_unscored_note")
    # never takes the Action Plan down
    assert "except Exception" in seg
    # the decision is not re-made in app.py
    assert "sector_cap_cover.decide(" not in seg


def test_the_module_ends_of_the_wiring_exist():
    assert callable(scc.risk_analysis_line)
    import inspect
    assert "decide(" in inspect.getsource(scc.risk_analysis_line)
    assert "unverified_caption(\"risk_sector\"" in inspect.getsource(scc.risk_analysis_line)
    assert "risk_sector" in inspect.getsource(asm.unverified_caption)


def test_home_still_renders_the_same_decide():
    src = _APP.read_text(encoding="utf-8")
    assert "sector_cap_cover.decide(_rebal_flag, _db_view_cover)" in src


# -- 6. surface wording: Home keeps its "Rebalance plan below" strings, Risk Analysis has none --

_HOME_NETTED = ("🏠 Today's Act Today call already sells all of BBB (Tech). That sale counts "
                "toward this sector trim; the 🔎 Rebalance plan below sizes only the rest.")
_HOME_NOT_NETTED = ("🏠 Today's Act Today call already sells all of BBB (Tech). The 🔎 Rebalance "
                    "plan below was sized before that sale; re-check it once the sale is logged.")
_HOME_PARTIAL = ("🏠 CCC also has its own sell in today's Act Today call; the 🔎 Rebalance plan "
                 "was sized before that sale and shrinks once it is logged; for that name, sell "
                 "the larger of the two amounts, not the two added together.")
_RA_NETTED = ("🏠 Today's Act Today call already sells all of BBB (Tech). That sale counts toward "
              "this sector trim, but the trim on this card was sized before it: subtract it, or "
              "re-check once the sale is logged.")
_RA_NOT_NETTED = ("🏠 Today's Act Today call already sells all of BBB (Tech). The trim on this "
                  "card was sized before that sale; re-check it once the sale is logged.")
_RA_PARTIAL = ("🏠 CCC also has its own sell in today's Act Today call; that sale counts toward "
               "this sector trim, which was sized before it, so re-check the trim once the sale "
               "is logged rather than adding the two together.")
_RA_PARTIAL_MANY = ("🏠 BBB and CCC also have their own sells in today's Act Today call; those "
                    "sales count toward this sector trim, which was sized before them, so "
                    "re-check the trim once the sales are logged rather than adding them "
                    "together.")
_HOME_PARTIAL_MANY = ("🏠 BBB and CCC also have their own sell in today's Act Today call; the 🔎 "
                      "Rebalance plan was sized before those sales and shrinks once they are "
                      "logged; for those names, sell the larger of the two amounts, not the two "
                      "added together.")


def _not_netted_rec():
    rec = _rec()
    rec["sector_value"] = None
    return rec


def test_home_strings_are_byte_identical_and_default_surface_is_home():
    for rec, cover, want in ((_rec(), _exit("BBB"), _HOME_NETTED),
                             (_not_netted_rec(), _exit("BBB"), _HOME_NOT_NETTED),
                             (_rec(), _sell("CCC"), _HOME_PARTIAL)):
        assert scc.decide(rec, cover)["line"] == want
        assert scc.decide(rec, cover, surface="home")["line"] == want


def test_risk_analysis_strings_exact():
    for rec, cover, want in ((_rec(), _exit("BBB"), _RA_NETTED),
                             (_not_netted_rec(), _exit("BBB"), _RA_NOT_NETTED),
                             (_rec(), _sell("CCC"), _RA_PARTIAL)):
        assert scc.decide(rec, cover, surface="risk_analysis")["line"] == want
        assert scc.risk_analysis_line(rec, cover) == {"state": "line", "text": want}


@pytest.mark.parametrize("cover", [
    _exit("AAA"), _sell("BBB"), {**_exit("AAA"), **_sell("BBB")}, _exit("ZZZ"),
    {**_exit("AAA"), **_exit("BBB"), **_exit("CCC")}, {**_exit("AAA"), **_exit("ZZZ")},
    {**_sell("BBB"), **_sell("CCC")},
])
@pytest.mark.parametrize("mk", [_rec, _not_netted_rec])
def test_risk_analysis_output_never_mentions_a_rebalance_plan_below(mk, cover):
    line = scc.risk_analysis_line(mk(), cover)["text"]
    assert line and "Rebalance" not in line and " below" not in line


def test_covered_and_outside_sentences_are_the_same_on_both_surfaces():
    cover = {**_exit("AAA"), **_exit("BBB"), **_exit("CCC")}
    assert (scc.decide(_rec(), cover, surface="risk_analysis")["line"]
            == scc.decide(_rec(), cover)["line"])
    outside = scc.decide(_rec(), _exit("ZZZ"))["line"]
    assert outside == scc.decide(_rec(), _exit("ZZZ"), surface="risk_analysis")["line"]


def test_surface_only_changes_the_line():
    for cover in (_exit("AAA"), _sell("BBB"), {}):
        a = scc.decide(_rec(), cover)
        b = scc.decide(_rec(), cover, surface="risk_analysis")
        a.pop("line"), b.pop("line")
        assert a == b


def test_unknown_surface_falls_back_to_home_text():
    assert scc.decide(_rec(), _exit("BBB"), surface="nope")["line"] == _HOME_NETTED


def test_partial_sellers_several_names_exact_on_both_surfaces():
    cover = {**_sell("BBB"), **_sell("CCC")}
    ra = scc.decide(_rec(), cover, surface="risk_analysis")["line"]
    assert ra == _RA_PARTIAL_MANY
    assert scc.risk_analysis_line(_rec(), cover)["text"] == _RA_PARTIAL_MANY
    home = scc.decide(_rec(), cover)["line"]
    assert home == _HOME_PARTIAL_MANY


def test_risk_analysis_never_says_sell_the_larger_of_the_two():
    for cover in (_sell("CCC"), {**_sell("BBB"), **_sell("CCC")},
                  {**_exit("BBB"), **_sell("CCC")}, {**_exit("AAA"), **_sell("BBB")}):
        for mk in (_rec, _not_netted_rec):
            text = scc.risk_analysis_line(mk(), cover)["text"]
            assert "larger of the two" not in text and "two amounts" not in text

"""U6b C2 + C3 (docs/plans/signals-catalyst-act-trim-mention-u6b.md, sections 2.2, 4 and 7 items
7-9): the app.py wiring of `act_sell_mention` (render only; app.py has no unit tests).

* The one verified read, `_verified_act_today_read()`, is EXECUTED here: its source is cut out
  of app.py by AST and run against a stubbed session, so the real gate legs (reduce cache state,
  session Brief offline, book epoch, Home's build date) are exercised, not just grepped. The
  legacy cover / sells accessors (`_verified_act_today_sell_cover`, `_verified_act_today_sells`)
  were deleted in A6 C12 (row ActTodayLegacyAccessorsUnused); the stale / offline / never-raises
  legs of the read are pinned in tests/test_tuneup_decision.py, and the tests below keep the
  cover-map guards (None vs empty, risk card and covered loser ignored) over the read's view.
* Grep / AST pins for the four call sites (📡 Signals, 🔔 Catalyst Watch, 🔗 Risk Analysis,
  ⚖️ Rebalancer), the `act_elsewhere` render branch, the card tags and lines, and that no
  new line is rendered through `unsafe_allow_html`.
* C3 (U6b-5 (a)): a Brief built on an earlier ET day no longer defers a Rebalancer trim or
  annotates a Risk Analysis card; the shared caption shows instead.
"""
import ast
from functools import lru_cache
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from stock_analyzer import act_sell_cover as asc
from stock_analyzer import act_sell_mention as asm
from stock_analyzer import act_today_view as atv
from stock_analyzer import coord_freshness as cf
from stock_analyzer import held_trim_owner as hto
from stock_analyzer import home_currency
from stock_analyzer import stale_withhold
from stock_analyzer import rebalancer as reb
from stock_analyzer import single_name_decision as snd
from stock_analyzer.constants import STOP_RECOVERY_MARGIN_PCT
from stock_analyzer.util import get_or_offline
from tests._ast_cache import shared_tree, source_segment
from tests.test_rebalancer import _drift_row

pytestmark = pytest.mark.fast

_APP = Path(__file__).resolve().parents[1] / "app.py"
_ET = ZoneInfo("America/New_York")
_TODAY = date(2026, 11, 25)
_NOW = datetime(2026, 11, 25, 21, 0, tzinfo=_ET)      # 21:00 ET = already 26 Nov in UTC


def _src() -> str:
    return _APP.read_text(encoding="utf-8")


@lru_cache(maxsize=None)
def _func_src(name: str) -> str:
    tree = shared_tree(_APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return source_segment(_src(), node)


def _read_fn(session: dict, *, today=_TODAY, now=_NOW, view_fn=None):
    """`_verified_act_today_read` cut out of app.py and bound to a stubbed session."""
    ns = {
        "st": SimpleNamespace(session_state=session),
        "_get_or_offline": get_or_offline,
        "act_today_view": view_fn or atv.act_today_view,
        "act_sell_mention": asm,
        "act_sell_cover": asc,
        "coord_freshness": cf,
        "stale_withhold": stale_withhold,      # A6 C2: the read now splits on the book state
        "pd": pd,
        "_today_et": lambda: today,
        "_now_et": lambda: now,
    }
    # The gate + view live in `_verified_act_today_read`; plus the book-state helpers it calls.
    for fn in ("_coord_cache_state", "_coord_epoch", "_holdings_pairs_sig", "_live_book_sig",
               "_current_book_state", "_frame_current", "_verified_act_today_read"):
        exec(compile(_func_src(fn), "<app.py>", "exec"), ns)
    return ns["_verified_act_today_read"]


def _cover(session: dict, **kw):
    """{TICKER: {"exit", "shares"}} the verified read's view sells, or None = couldn't check
    (what the deleted `_verified_act_today_sell_cover` returned; None never becomes {})."""
    read = _read_fn(session, **kw)()
    if read is None or read["view"] is None:
        return None
    return asc.view_sell_cover(read["view"])


def _session(*, built=_TODAY, epoch=3, stamp=3, act=None, rev=None, reduce_calls=None,
             brief_offline=False, bundle_offline=False, memo=True):
    pe = pd.DataFrame([{"Ticker": "SNOW", "Gap to Stop (%)": 10.0, "Stop": 45.0}])
    brief = {"act_today": list(act or []), "review_list": list(rev or [])}
    # A6 C2: a CURRENT book: the live holdings are the ones the memo was built for.
    hrows = [{"Ticker": "SNOW", "Shares": 10.0, "Avg Cost ($)": 50.0, "Asset Type": "Stock"}]
    s = {
        "holdings_df": pd.DataFrame(hrows),
        "_reduce_calls": {} if reduce_calls is None else reduce_calls,
        "_daily_brief_offline": brief_offline,
        "_coord_epoch": epoch,
        "_coord_stamps": {"_reduce_calls": stamp},
        "_port_df_enriched": pe,
        "_live_prices": {},
    }
    if memo:
        s["_home_synth_cache"] = {
            "date": None if built is None else built.isoformat(),
            "epoch": epoch,
            "book_sig": home_currency.holdings_signature(hrows),
            "bundle": {"_daily_brief": brief, "_daily_brief_offline": bundle_offline},
        }
    return s


_SELL = [{"kind": "deterioration_trim", "ticker": "SNOW"}]


# -- the verified read's cover map, executed ---------------------------------------------------

def test_the_cover_map_names_the_act_sells_when_every_leg_holds():
    s = _session(act=[{"kind": "deterioration_trim", "ticker": "SNOW", "trim_shares": 3},
                      {"kind": "stop_breach", "ticker": "TGT"}])
    assert _cover(s) == {"SNOW": {"exit": False, "shares": 3},
                         "TGT": {"exit": True, "shares": None}}
    assert set(_cover(_session(act=_SELL))) == {"SNOW"}


def test_the_cover_map_checked_and_clean_is_the_empty_map_not_none():
    got = _cover(_session())
    assert got == {} and got is not None


def test_the_cover_map_ignores_a_risk_attribution_card_and_a_covered_loser():
    s = _session(act=[{"kind": "risk", "ticker": "SNOW", "action": "RISK"}],
                 rev=[{"icon": "📅", "ticker": "SNOW",
                       "action": {"type": "WATCH", "covered_by": "SNOW"}}],
                 reduce_calls={"SNOW": {}})
    assert _cover(s) == {}


# -- helper wiring pins (grep / AST) --------------------------------------------------------

def test_the_read_reads_the_documented_inputs_and_the_legacy_accessors_are_gone():
    # A4 C1: the gate + view live in `_verified_act_today_read` (`act_sell_mention.verified_view`).
    h = _func_src("_verified_act_today_read")
    assert '_coord_cache_state("_reduce_calls")' in h
    assert '"_daily_brief_offline"' in h
    assert "coord_freshness.classify(" in h and '"_reduce_calls"' in h
    assert '_get_or_offline(_vs_memo, "date")' in h
    assert "_today_et()" in h and "act_sell_mention.verified_view(" in h
    assert "act_today_view(" in h
    assert "except Exception as _vs_err:" in h and "getLogger(__name__).warning(" in h
    assert h.rstrip().endswith("return None")
    # A6 C12: the legacy cover / sells accessors are gone; no name, call or comment points at them
    assert "_verified_act_today_sell" not in _src()


def test_the_four_surfaces_call_the_shared_helper():
    src = _src()
    # A4 C3a-ii: 📡 Signals reads the verified Act Today once and derives its sells set (None =
    # couldn't check, never an empty set) from the cover it states its card decisions over
    assert "_sa_read = _verified_act_today_read()" in src
    # (A6 C5: the sells set is now `signals_page`'s, built from the same view cover)
    assert '_sa_sells = _sa_page["sells"]' in src
    # A6 C8a: 🔔 Catalyst reads the verified Act Today once and decides each card through
    # `stale_withhold.playbook_card` (it was `_pb_sells = _verified_act_today_sells()`)
    assert "_pb_read = _verified_act_today_read()" in src
    # A4 C3a-i: the Risk Analysis single-name card states its decision over the page's one
    # verified read (`_ra_read` -> `_ra_cover`), not its own `_verified_act_today_sell_cover()` call
    assert "_ra_read = _verified_act_today_read()" in src
    assert "_sn_sell = " not in src
    # A4 C3a-iii: the ⚖️ Rebalancer relays Act Today over its own verified read (its rows state
    # `single_name_decision` decisions; a stale read is said per row)
    assert "_rb_read = _verified_act_today_read()" in src
    assert "act_read=_rb_read" in src
    assert "_rb_sells = _verified_act_today_sell_cover()" not in src


def _signals_tab_segment() -> str:
    src = _src()
    start = src.index("    with _sa_tab1:")
    return src[start:src.index("    with _sa_tab2:", start)]


def test_signals_computes_the_sells_once_before_and_independent_of_the_offline_branch():
    seg = _signals_tab_segment()
    # A4 C3a-ii: one `_verified_act_today_read()` (the sells set is its cover's key set)
    assert seg.count("_verified_act_today_read()") == 1
    assert "_verified_act_today_sells()" not in seg
    assert seg.index('_sa_sells = _sa_page["sells"]') < seg.index("if _sa_offline:")
    # the unverified caption shows when the sells are None (A6 C5: stated with its reason);
    # offline pages still name the sells
    assert "elif _sa_sells is None:" in seg
    assert 'act_sell_mention.unverified_caption("signals", why=_sa_page["why"])' in seg
    assert "if _sa_sells is not None and _sa_offline:" in seg


def test_signals_folds_the_sells_into_the_headline_after_decide():
    seg = _signals_tab_segment()
    assert seg.index("signals_headline.decide(") < seg.index("act_sell_mention.signals_headline(")
    # card_tickers = the rendered action cards; breach_named = breached alerts the Brief's
    # sell clause already names (active_breach is empty unless the Brief is built)
    assert 'act_sell_mention.signals_headline(\n                _sa_head, _sa_sells,' in seg
    assert '[_a_act["ticker"] for _a_act in actions]' in seg
    assert '_a_al.get("breached")} & set(_sa_active_br))' in seg
    assert '_sa_head = _sa_mention["head"]' in seg


def test_act_elsewhere_is_rendered_with_st_info_and_the_line_with_st_caption():
    tree = shared_tree(_APP)
    hit = [n for n in ast.walk(tree) if isinstance(n, ast.If)
           and "['kind'] == 'act_elsewhere'" in ast.unparse(n.test)
           and "st.info(" in ast.unparse(n.body[0])]
    assert len(hit) == 1
    seg = _signals_tab_segment()
    assert 'st.caption(_sa_mention["line"])' in seg
    assert "st.caption(_sa_off_line)" in seg


def test_signals_cards_carry_the_tag_and_state_the_decision_not_a_follow_up_line():
    # A4 C3a-ii: the U6b "follow Act Today first" st.info under "WHAT TRIGGERED THIS" is gone; a
    # trim / review card states today's decision (`signals_card_decision`) instead, and the
    # expander title keeps the "Act Today sell" tag (it also covers the add card).
    seg = _signals_tab_segment()
    assert "{act_sell_mention.card_tag(ticker, _sa_sells)}" in seg
    assert "act_sell_mention.signals_card_line(" not in seg
    assert "_sa_card_line" not in seg
    # the decision is made BEFORE the card's expander (its header and open state read it)
    card_exp = seg.index("with st.expander(", seg.index("for act in actions:"))
    assert seg.index("signals_card_decision.decide_read(") < card_exp < seg.index("WHAT TRIGGERED THIS")


def _catalyst_segment() -> str:
    src = _src()
    start = src.index("def _render_holdings_earnings(port_df, held_data):")
    return src[start:src.index('if st.session_state.get("_readonly"):', start)]


def test_catalyst_computes_once_above_the_playbook_loop():
    # A6 C8a: one verified read; each card states its own decision (a withheld card says why),
    # so the old "couldn't check" caption is gone.
    seg = _catalyst_segment()
    assert seg.count("_verified_act_today_read()") == 1
    assert "_verified_act_today_sells()" not in seg
    read_at = seg.index("_pb_read = _verified_act_today_read()")
    assert seg.index("st.markdown(\"#### 📋 Pre-Earnings Playbook\")") < read_at
    assert read_at < seg.index("for _pb in _playbook:")
    assert 'unverified_caption("catalyst")' not in seg
    # the read is inside the non-empty-playbook block
    assert seg.index("if _playbook:") < read_at


def test_catalyst_header_label_is_unchanged_and_only_gains_the_tag():
    seg = _catalyst_segment()
    # EWSiblings (23): the header word comes from the shared map (never raw HOLD_OR_ADD).
    assert "_act_label = act_sell_mention.catalyst_header_label(_action)" in seg
    assert "{act_sell_mention.card_tag(_pb['ticker'], _pbc['tag_sells'])}" in seg
    action_box = seg.index("Pre-Earnings Action:")
    line_at = seg.index("act_sell_mention.catalyst_line(")
    assert action_box < line_at < seg.index("# Watch flags ride along")
    assert '_pb["ticker"], _action, _pbc["line_sells"])' in seg
    assert "st.info(_pb_sell_line)" in seg
    # the MONITOR re-evaluate text is not vetoed by the mention
    assert "be prepared to exit at the open" in seg


def test_every_expander_label_that_takes_a_tag_is_a_card_header():
    tree = shared_tree(_APP)
    tagged = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
              and isinstance(n.func, ast.Attribute) and n.func.attr == "expander"
              and n.args and "act_sell_mention.card_tag(" in ast.unparse(n.args[0])]
    # Signals action cards + Catalyst playbook cards (the Rebalancer's partly-covered trim
    # rows went with A4 C3a-iii: its rows state a decision, not a size)
    assert len(tagged) == 2


def test_no_act_sell_mention_text_is_rendered_through_unsafe_allow_html():
    tree = shared_tree(_APP)
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and any(
                k.arg == "unsafe_allow_html" for k in n.keywords)):
            continue
        for sub in ast.walk(n):
            assert not (isinstance(sub, ast.Name) and sub.id == "act_sell_mention"), \
                f"act_sell_mention text inside unsafe_allow_html at line {n.lineno}"
            assert not (isinstance(sub, ast.Name) and sub.id in (
                "_sa_card_line", "_pb_sell_line", "_sa_mention", "_sa_off_line")), n.lineno


def test_the_new_text_is_rendered_only_by_st_info_or_st_caption():
    tree = shared_tree(_APP)
    allowed = {"info", "caption"}
    bad = []
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "st"
                and n.func.attr not in allowed and n.func.attr != "expander"):
            if any(isinstance(s, ast.Name) and s.id in (
                    "_sa_card_line", "_pb_sell_line", "_sa_off_line") for s in ast.walk(n)):
                bad.append((n.lineno, n.func.attr))
    assert not bad, bad


def test_navigation_is_untouched_by_the_new_code():
    h = _func_src("_verified_act_today_read")
    assert "nav_page" not in h and "_pending_page" not in h


# -- C3: Risk Analysis and the Rebalancer move onto the shared gate ----------------------------

def test_risk_analysis_and_rebalancer_no_longer_build_their_own_view():
    src = _src()
    ra = src[src.index('elif page == "🔗 Risk Analysis":'):]
    ra = ra[:ra.index("(_ra_tab_dash, _ra_tab_action,")]
    assert "act_today_view(" not in ra and "coord_freshness" not in ra
    rb = src[src.index("_rb_add = stale_withhold.rebalance_add("):]
    rb = rb[:rb.index("# ── Sentiment Velocity")]
    assert "act_today_view(" not in rb
    assert "coord_freshness.classify(" not in rb


def _risk_state(sells):
    d = hto.risk_analysis_single_name_line("SNOW", sells, {}, 17.4, 8, 100, 5)
    return d["state"]


def test_a_day_old_memo_gives_risk_analysis_no_brief_owns_and_the_shared_caption():
    old = _session(act=_SELL, built=_TODAY - timedelta(days=1))
    fresh = _session(act=_SELL)
    # (a deterioration_trim here carries no count: unknown size, the card stays with a line;
    # an exit would defer it)
    assert _risk_state(_cover(fresh)) == "unknown"
    sells = _cover(old)
    assert sells is None
    # the page then shows the unverified state, and app.py swaps in the shared caption
    assert _risk_state(sells) == "unverified"
    cap = asm.unverified_caption("risk", "SNOW")
    assert "built on an earlier day" in cap and "SNOW" in cap


def _two_trims():
    return [
        _drift_row("AAA", "TRIM", 8.0, 8_000.0, price=100.0, current=18.0, target=10.0),
        _drift_row("BBB", "TRIM", 6.0, 6_000.0, price=100.0, current=16.0, target=10.0),
    ]


def test_a_day_old_memo_relays_no_rebalancer_decision():
    # a sized sale (500 shares) that covers AAA's 80-share row, on a book whose view really sells AAA
    act = [{"kind": "deterioration_trim", "ticker": "AAA", "trim_shares": 500}]
    s_ok = _session(act=act)
    s_ok["_port_df_enriched"] = pd.DataFrame(
        [{"Ticker": "AAA", "Gap to Stop (%)": 10.0, "Stop": 45.0}])
    s_old = _session(act=act, built=_TODAY - timedelta(days=1))
    s_old["_port_df_enriched"] = s_ok["_port_df_enriched"]
    book = pd.DataFrame([{"Ticker": "AAA", "Weight (%)": 18.0, "Shares": 180},
                         {"Ticker": "BBB", "Weight (%)": 16.0, "Shares": 160}])
    fresh_sells = _cover(s_ok)
    assert set(fresh_sells) == {"AAA"}
    plan_fresh = reb.build_rebalance_plan(pd.DataFrame(_two_trims()), 100_000.0,
                                          act_sell_cover=fresh_sells, port_df=book)
    # A4 C3a-iii: AAA relays the sale, BBB states no trim; neither row sizes one
    states = {r["ticker"]: r["decision"]["state"] for r in plan_fresh["overweight"]}
    assert states == {"AAA": snd.STATE_ACT_SELLS, "BBB": snd.STATE_NONE}

    old_sells = _cover(s_old)
    assert old_sells is None
    plan_old = reb.build_rebalance_plan(pd.DataFrame(_two_trims()), 100_000.0,
                                        act_sell_cover=old_sells, port_df=book)
    # a day-old memo: no row claims a sale or "no trim"; each says the check couldn't run
    assert [(r["ticker"], r["decision"]["state"]) for r in plan_old["overweight"]] == [
        ("AAA", snd.STATE_UNCHECKED), ("BBB", snd.STATE_UNCHECKED)]
    assert "built on an earlier day" in asm.unverified_caption("rebalancer")


def test_a_stale_book_still_withholds_both_surfaces():
    s = _session(act=_SELL, epoch=5, stamp=4)
    assert _cover(s) is None


def test_the_helper_uses_the_stop_recovery_constant_not_a_literal():
    h = _func_src("_verified_act_today_read")
    assert "STOP_RECOVERY_MARGIN_PCT" in h
    assert STOP_RECOVERY_MARGIN_PCT is not None


def test_signals_no_alerts_branch_reads_the_shared_note():
    # EWSiblings (25): the no-alerts branch takes its tone + text from
    # act_sell_mention.signals_no_alerts_note(_sa_sells), never a bare st.success.
    src = _src()
    at = src.index("elif not alert_list:")
    # 900 (was 600): R3 C4 adds a memo-currency step-down line before the render.
    seg = src[at:at + 900]
    assert "act_sell_mention.signals_no_alerts_note(_sa_sells)" in seg
    # 3C C6: the shared note goes through sell_check_notice.no_alerts_note, which keeps the
    # base tone (success / info) and steps the green one down to neutral (st.info).
    assert ("sell_check_notice.no_alerts_note(\n                (_sa_na_kind, _sa_na_text), "
            '_sa_sc_items, _sa_head["kind"])') in seg
    assert '(st.success if _sa_na["tone"] == "success" else st.info)(_sa_na["text"])' in seg
    assert 'st.success("✅ No active alerts' not in seg
    # R3 C4: the memo-currency step-down runs before the render.
    assert (seg.index("home_currency.signals_no_alerts_step_down(_sa_na, _sa_memo_state)")
            < seg.index('(st.success if _sa_na["tone"]'))


def test_signals_checklist_never_says_reduce_now():
    # EWSiblings (2): the Decision Checklist sits on add / Hold cards too.
    src = _src()
    assert "= reduce now" not in src
    assert "consider reducing before report" not in src
    # A4 C3a-ii: the line states the fact only; the card's "Today's decision" box is the call.
    assert "a report this close can move the price sharply in one session.\", " in src
    assert "Weigh it before acting on this card." not in src
    assert "— the report lands within a month." in src

"""R7 C1: Brief sell-side honesty (AtRiskBriefSilent, MacroTrimUnread, the K1 clause).

Covers `stop_proximity` (the one at-risk band and the Awareness WATCH item), the Brief's
approaching-stop loop (an at-risk name whose stop card is suppressed is no longer silent),
the Signals / Brief / lifecycle agreement at the band edge, the K6 sell-check kind
(`macro_unread`), the premarket stance's "unread" input line and the app.py wiring pins.
Every threshold is read from `constants.py`; no network, no DB."""
import ast
from datetime import date, datetime
from pathlib import Path

import pytest

import stock_analyzer.daily_briefing as db
from stock_analyzer import decision_bucket as dbk
from stock_analyzer import home_risk_synthesis as hrs
from stock_analyzer import portfolio as pf
from stock_analyzer import position_lifecycle as plc
from stock_analyzer import premarket_stance as ps
from stock_analyzer import sell_check_notice as scn
from stock_analyzer import stop_proximity as sp
from stock_analyzer.constants import (
    POSITION_AT_RISK_GAP_PCT,
    STOP_RAISE_MIN_STEP_PCT,
    STOP_TIGHTEN_ATR_MULT,
)
from stock_analyzer.market_time import ET
from tests.conftest import make_port_df

pytestmark = pytest.mark.fast

_ROOT = Path(__file__).resolve().parent.parent
_APP = (_ROOT / "app.py").read_text(encoding="utf-8")
_TODAY = date(2026, 12, 10)
_EDGE = POSITION_AT_RISK_GAP_PCT


# ------------------------------------------------------------------ in_at_risk_band

@pytest.mark.parametrize("gap,want", [
    (_EDGE - 0.1, True), (_EDGE, True), (_EDGE + 0.1, False),
    (0.01, True), (0.0, False), (-0.01, False), (-5.0, False),
    (float("nan"), False), (float("inf"), False), (float("-inf"), False),
    (None, False), ("2.5", False), (True, False), ([], False),
])
def test_in_at_risk_band_boundaries(gap, want):
    assert sp.in_at_risk_band(gap) is want


def test_in_at_risk_band_accepts_numpy_and_int_numbers():
    import numpy as np
    assert sp.in_at_risk_band(np.float64(2.0)) is True
    assert sp.in_at_risk_band(np.int64(2)) is True
    assert sp.in_at_risk_band(np.float64("nan")) is False


# ------------------------------------------------------------------ Brief: fixtures

def _df(gap, stop, price=100.0, pnl=0.0, stop_type=None, w=5.0):
    rows = [{"ticker": "AAA", "weight": w, "price": price, "shares": 100, "pnl_pct": pnl,
             "gap_to_stop": gap, "stop": stop}]
    df = make_port_df(rows)
    if stop_type is not None:
        df["Stop Type"] = stop_type
    return df


def _review(gap, stop, atr=2.0, act=None, deterioration=None, today=_TODAY, **kw):
    df = _df(gap, stop, **kw)
    held = {"AAA": {"atr": atr}}
    return db._review_list(df, [], [], held, today, portfolio_value=200_000.0,
                           act_today=act if act is not None else [],
                           deterioration=deterioration)


def _aware(items, ticker="AAA"):
    return [i for i in items if i.get("ticker") == ticker
            and (i.get("action") or {}).get("type") == "WATCH"
            and str(i.get("headline", "")).startswith("within ")]


def _stop_cards(items, ticker="AAA"):
    return [i for i in items if i.get("ticker") == ticker
            and (i.get("action") or {}).get("type") in ("TIGHTEN_ONLY", "TRIM_AND_TIGHTEN")]


# price 100, atr 2.0 -> tightened level = 100 - 1.5 * 2.0 = 97.0
_NEW_STOP = 100.0 - STOP_TIGHTEN_ATR_MULT * 2.0
_MEETS_STOP = 98.0            # at or above 97.0: the "already meets it" skip
_MIN_STEP_ATR = (100.0 - 96.0) / STOP_TIGHTEN_ATR_MULT   # tightened level 96.0
_MIN_STEP_STOP = 96.0 - 100.0 * STOP_RAISE_MIN_STEP_PCT / 100 / 2   # raise of half the minimum step


def test_meets_skip_on_an_in_band_name_gives_one_awareness_watch():
    items = _review(2.0, _MEETS_STOP)
    aw = _aware(items)
    assert len(aw) == 1 and _stop_cards(items) == []
    it = aw[0]
    assert it["action"] == {"type": "WATCH"}
    assert it["headline"] == "within 2.0% of its stop $98.00"
    assert "already sits at or above the tightened level" in it["why"]
    assert "on the stop today" in it["why"]
    assert it["trigger"] == "A close below the stop = full exit at the next open."
    assert it["priority"] == "low" and it["icon"] == "📍"
    assert it["weight"] == 5.0 and it["lifecycle"] == "at_risk"


def test_min_step_skip_on_an_in_band_name_gives_one_awareness_watch_with_its_own_why():
    items = _review(2.0, _MIN_STEP_STOP, atr=_MIN_STEP_ATR)
    aw = _aware(items)
    assert len(aw) == 1 and _stop_cards(items) == []
    why = aw[0]["why"]
    assert f"less than {STOP_RAISE_MIN_STEP_PCT:g}% of the price above the current stop" in why
    assert "too small a raise to act on" in why and "on the stop today" in why
    assert "already sits at or above" not in why


def test_the_two_why_variants_differ_and_both_say_nothing_changes_on_the_stop():
    meets = sp.awareness_item("A", 2.0, 98.0, "", 5.0, 0.0, reason=sp.REASON_MEETS)["why"]
    step = sp.awareness_item("A", 2.0, 98.0, "", 5.0, 0.0, reason=sp.REASON_MIN_STEP)["why"]
    assert meets != step
    for w in (meets, step):
        assert w.endswith("so there is nothing to change on the stop today.")


def test_awareness_item_strings_have_no_markdown_or_dollar_pair():
    for reason in (sp.REASON_MEETS, sp.REASON_MIN_STEP):
        it = sp.awareness_item("AAA", 2.5, 97.5, "Trailing Stop", 5.0, 1.0, reason=reason)
        assert it["headline"] == "within 2.5% of its trailing stop $97.50"
        assert it["headline"].count("$") == 1
        for k in ("why", "trigger"):
            assert "$" not in it[k] and "**" not in it[k] and "<" not in it[k]
        assert "**" not in it["headline"]


def test_the_item_buckets_to_awareness_and_renders_as_a_watch():
    (it,) = _aware(_review(2.0, _MEETS_STOP))
    x = {**it, "_source": "review"}
    assert dbk.classify_bucket(x) == "aware"
    split = dbk.split_defensive([], [it])
    assert [i["ticker"] for i in split["aware"]] == ["AAA"] and split["act"] == []


def test_the_item_carries_every_key_the_review_card_renderer_reads():
    (it,) = _aware(_review(2.0, _MEETS_STOP))
    for k in ("priority", "icon", "ticker", "headline", "action", "why", "trigger",
              "weight", "lifecycle"):
        assert k in it, k


def test_an_in_band_name_with_an_unmet_stop_gets_the_card_and_no_awareness_item():
    items = _review(2.0, 90.0)
    assert len(_stop_cards(items)) == 1 and _aware(items) == []


@pytest.mark.parametrize("kind", ["stop_breach", "deterioration_exit"])
def test_a_name_an_act_card_fully_exits_gets_no_awareness_item(kind):
    items = _review(2.0, _MEETS_STOP, act=[{"kind": kind, "ticker": "AAA"}])
    assert _aware(items) == []


def test_a_name_at_the_exit_tier_of_the_deterioration_check_gets_no_awareness_item():
    det = [{"ticker": "AAA", "tier": "EXIT", "peak": 120.0, "dd_from_peak_pct": 20.0,
            "trend_ma": 50, "weight_pct": 5.0, "shares": 100, "price": 100.0}]
    assert _aware(_review(2.0, _MEETS_STOP, deterioration=det)) == []


def test_a_name_with_a_stop_breach_card_gets_no_awareness_item_even_beside_a_partial_card():
    act = [{"kind": "stop_breach", "ticker": "AAA"}, {"kind": "sell_signal", "ticker": "AAA"}]
    assert _aware(_review(2.0, _MEETS_STOP, act=act)) == []


_NEWS = {"kind": "critical_news", "ticker": "AAA"}


def test_a_critical_news_act_card_on_the_name_suppresses_the_awareness_item_meets_path():
    # the news card states the stop in force itself (B2 C1; it used to ask for a tighter manual
    # stop, which "nothing to change on the stop" would have contradicted): a second item on the
    # same stop is redundant
    assert _aware(_review(2.0, _MEETS_STOP, act=[dict(_NEWS)])) == []
    assert len(_aware(_review(2.0, _MEETS_STOP, act=[]))) == 1      # same name, no news card


def test_a_critical_news_act_card_on_the_name_suppresses_the_awareness_item_min_step_path():
    assert _aware(_review(2.0, _MIN_STEP_STOP, atr=_MIN_STEP_ATR, act=[dict(_NEWS)])) == []
    assert len(_aware(_review(2.0, _MIN_STEP_STOP, atr=_MIN_STEP_ATR, act=[]))) == 1


def test_a_critical_news_card_on_another_name_does_not_suppress_it():
    other = {"kind": "critical_news", "ticker": "ZZZ"}
    assert len(_aware(_review(2.0, _MEETS_STOP, act=[other]))) == 1


def test_just_outside_the_band_with_the_stop_meeting_it_gets_no_item():
    items = _review(_EDGE + 0.1, _MEETS_STOP)
    assert _aware(items) == [] and _stop_cards(items) == []


def test_exactly_at_the_band_edge_gets_the_item():
    assert len(_aware(_review(_EDGE, _MEETS_STOP))) == 1


def test_a_breached_or_missing_gap_gets_no_item():
    for gap in (0.0, -1.0, None):
        assert _aware(_review(gap, _MEETS_STOP)) == []


def test_the_profit_lock_trim_stays_suppressed_with_the_card():
    items = _review(2.0, _MEETS_STOP, pnl=40.0)
    assert [i for i in items if (i.get("action") or {}).get("type") == "TRIM_AND_TIGHTEN"] == []
    assert len(_aware(items)) == 1


def test_one_item_per_name_per_brief():
    assert len(_aware(_review(2.0, _MEETS_STOP))) == 1


def test_the_critical_card_text_prints_the_constant_not_a_literal():
    items = _review(2.0, 90.0, pnl=40.0)
    (card,) = _stop_cards(items)
    assert f"within {POSITION_AT_RISK_GAP_PCT:g}%" in card["why"]
    assert "< 3%" not in card["why"]


# ------------------------------------------------------------------ Signals / Brief / lifecycle agree

def _signals_df(gap):
    """A real portfolio frame whose Gap to Stop is `gap` (AAA at 100, stop at 100 - gap)."""
    stop = round(100.0 * (1 - gap / 100.0), 2)
    loaded = {"AAA": {"current_price": 100.0, "stop": 90.0, "atr": 3.0, "sector": "Technology",
                      "rec": {"icon": "🟢", "label": "Buy"}, "total": 70}}
    hs = {"AAA": {"stop": stop, "label": "Trailing Stop", "basis": "full", "binding": "trailing",
                  "note": "", "since": date(2026, 9, 1), "atr_last": 2.5, "hw_close": 110.0,
                  "components": {"entry": 80.0, "trailing": stop, "ratchet": None}}}
    return pf.build_portfolio_df(
        [{"Ticker": "AAA", "Shares": 10, "Avg Cost ($)": 80.0}], loaded, held_stops=hs)


def _stop_alerts(df, now=None):
    return [a for a in pf.alerts(df, None, now_et=now) if a["category"] == "stop"]


@pytest.mark.parametrize("gap", [_EDGE - 0.1, _EDGE, _EDGE + 0.1])
def test_signals_brief_and_lifecycle_agree_at_the_band_edge(gap):
    df = _signals_df(gap)
    g = float(df["Gap to Stop (%)"].iloc[0])
    in_band = g <= _EDGE
    alerts = _stop_alerts(df)
    assert len(alerts) == 1
    assert (alerts[0]["level"] == "danger") is in_band
    # The Brief reads the SAME number from the same frame
    brief = _review(g, _MEETS_STOP)
    assert (len(_aware(brief)) == 1) is in_band
    # ... and the lifecycle badge says at_risk exactly then
    assert (plc.classify_position_state(100, 0.0, g) == "at_risk") is in_band


def test_the_signals_alert_at_the_edge_reads_red_with_the_new_wording():
    df = _signals_df(_EDGE)
    (a,) = _stop_alerts(df)
    g = float(df["Gap to Stop (%)"].iloc[0])
    assert g == _EDGE
    assert a["level"] == "danger"
    assert a["msg"] == (f"🔴 **AAA** is within {g:.1f}% of stop ${df['Stop'].iloc[0]:.2f}. "
                        "A close below it is a full exit at the next open.")
    assert "review immediately" not in a["msg"] and a["msg"].count("$") == 1


def test_home_banner_at_exactly_the_edge_reads_action_required():
    """Pins the named side effect of the inclusive band: a danger alert at the edge."""
    df = _signals_df(_EDGE)
    al = pf.alerts(df, None)
    n_danger = sum(1 for a in al if a["level"] == "danger")
    n_warning = sum(1 for a in al if a["level"] == "warning")
    assert n_danger >= 1
    label, _ = hrs.classify_risk_banner(n_danger, n_warning, None,
                                        corr_unchecked=[], corr_coverage=None)
    assert label == "Action Required"


def test_lifecycle_badge_state_unchanged_for_breach_and_unknown_gaps():
    assert plc.classify_position_state(100, 0.0, 0.0) == "exit"
    assert plc.classify_position_state(100, 0.0, -2.0) == "exit"
    assert plc.classify_position_state(100, 0.0, None) == "established"
    assert plc.classify_position_state(100, 0.0, float("nan")) == "established"
    assert plc.classify_position_state(1, 0.0, _EDGE) == "at_risk"


# ------------------------------------------------------------------ no literal 3.0 / constant compares left

def _compares_against(tree, name):
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare):
            for c in [n.left, *n.comparators]:
                if isinstance(c, ast.Name) and c.id == name:
                    hits.append(n.lineno)
    return hits


def test_no_bare_three_point_zero_in_the_brief_review_builder():
    tree = ast.parse((_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_review_list")
    lits = [n.lineno for n in ast.walk(fn)
            if isinstance(n, ast.Constant) and isinstance(n.value, float) and n.value == 3.0]
    assert lits == []
    src = (_ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert "< 3%" not in src


@pytest.mark.parametrize("rel", ["stock_analyzer/portfolio.py", "stock_analyzer/position_lifecycle.py",
                                 "stock_analyzer/daily_briefing.py"])
def test_no_site_compares_against_the_at_risk_constant_itself(rel):
    """The band lives in `stop_proximity`; a second comparison site is how the `<` / `<=`
    mismatch happened."""
    tree = ast.parse((_ROOT / rel).read_text(encoding="utf-8"))
    assert _compares_against(tree, "POSITION_AT_RISK_GAP_PCT") == []


@pytest.mark.parametrize("rel,needle", [
    ("stock_analyzer/portfolio.py", "_stop_proximity.in_at_risk_band(gap)"),
    ("stock_analyzer/portfolio.py", "_stop_proximity.in_at_risk_band(_gap)"),
    ("stock_analyzer/position_lifecycle.py", "in_at_risk_band(gap_to_stop_pct)"),
    ("stock_analyzer/daily_briefing.py", "_stop_proximity.in_at_risk_band(gap)"),
])
def test_every_band_site_calls_the_one_helper(rel, needle):
    assert needle in (_ROOT / rel).read_text(encoding="utf-8")


# ------------------------------------------------------------------ time-context matrix

# The Review list and the Signals alert read the gap from port_df as given and take no clock of their own
# beyond `today` (earnings arithmetic): a weekend visit on Friday's close gap, a pre-open or after-hours
# visit, a holiday and both DST change days must all read the same.
_DAYS = [
    date(2026, 12, 11),    # Friday
    date(2026, 12, 12),    # Saturday visit, Friday's close gap
    date(2026, 12, 13),    # Sunday
    date(2026, 12, 14),    # Monday
    date(2026, 12, 25),    # NYSE holiday
    date(2026, 11, 1),     # DST ends
    date(2027, 3, 14),     # DST begins
]


def test_the_review_item_is_identical_on_every_day_of_the_time_matrix():
    ref = _aware(_review(2.5, _MEETS_STOP, today=_DAYS[0]))
    assert len(ref) == 1
    for d in _DAYS[1:]:
        assert _aware(_review(2.5, _MEETS_STOP, today=d)) == ref, d


@pytest.mark.parametrize("now", [
    ET.localize(datetime(2026, 12, 12, 11, 0)),     # Saturday
    ET.localize(datetime(2026, 12, 14, 8, 14)),     # Monday pre-open
    ET.localize(datetime(2026, 12, 14, 17, 0)),     # Monday after hours
    ET.localize(datetime(2026, 11, 1, 9, 45)),      # DST ends
    ET.localize(datetime(2027, 3, 14, 10, 45)),     # DST begins
])
def test_the_signals_alert_is_identical_at_every_clock(now):
    df = _signals_df(2.5)
    assert _stop_alerts(df, now) == _stop_alerts(df, None)
    assert _stop_alerts(df, now)[0]["level"] == "danger"


# ------------------------------------------------------------------ K6 macro_unread

def _brief_si(**si):
    return {"sell_inputs": si}


def test_k6_macro_unread_true_adds_the_item():
    its = scn.items(_brief_si(macro_unread=True))
    assert its == [{
        "kind": "macro_unread", "short": "macro calendar couldn't be read",
        "text": ("The macro-event calendar couldn't be read this run, so no pre-event trim or "
                 "macro card could be raised today. Check the Economic Calendar before relying "
                 "on today's calls."),
    }]
    assert scn.KIND_MACRO_UNREAD == "macro_unread"


@pytest.mark.parametrize("si", [
    {"macro_unread": False}, {"macro_unread": None}, {"macro_unread": "yes"}, {"macro_unread": 1},
    {}, {"manual_stops_unread": False},
])
def test_k6_false_absent_or_junk_says_nothing(si):
    assert scn.items(_brief_si(**si)) == []


def test_k6_an_older_brief_without_sell_inputs_says_nothing():
    assert scn.items({}) == []
    assert scn.items({"sell_inputs": None}) == []


def test_k6_steps_the_home_chip_down_like_the_other_kinds():
    its = scn.items(_brief_si(macro_unread=True))
    assert scn.header_short(its) == "macro calendar couldn't be read"
    label, _ = hrs.chip_after_sell_checks("All Clear", "#00C851", its, brief_offline=False)
    assert label == hrs.RISK_BANNER_INCOMPLETE_LABEL
    ok = scn.items(_brief_si(macro_unread=False))
    assert hrs.chip_after_sell_checks("All Clear", "#00C851", ok, brief_offline=False)[0] == "All Clear"
    # a non-green label passes through untouched
    assert hrs.chip_after_sell_checks("Monitor", "#fb3", its, brief_offline=False)[0] == "Monitor"


def test_k6_counts_with_the_other_kinds_and_is_plain_text():
    its = scn.items({"sell_inputs": {"macro_unread": True, "manual_stops_unread": True,
                                     "stopless": [], "unpriced": {}, "spy_6mo_stale": None}})
    assert [i["kind"] for i in its] == ["manual_stops_unread", "macro_unread"]
    assert scn.header_short(its) == "2 sell checks couldn't fully run"
    for i in its:
        assert "$" not in i["text"] and "**" not in i["text"] and "<" not in i["text"]
    assert scn.no_trade_caption(scn.items(_brief_si(macro_unread=True))).startswith(
        "No trade calls today, but this is not an all-clear: the macro calendar couldn't be read")


# ------------------------------------------------------------------ K1 clause

def test_k1_text_names_the_portfolio_beta_for_one_name():
    (it,) = scn.items(_brief_si(unpriced={"ANT": "Tech"}))
    assert ("the sector and single-name size limits and the portfolio beta were measured "
            "without it.") in it["text"]


def test_k1_text_names_the_portfolio_beta_for_several_names():
    (it,) = scn.items(_brief_si(unpriced={"ANT": "Tech", "ZZZ": "Health"}))
    assert ("the sector and single-name size limits and the portfolio beta were measured "
            "without them.") in it["text"]
    assert "ANT and ZZZ were left out" in it["text"]


# ------------------------------------------------------------------ premarket stance: unread vs none

def test_stance_inputs_mark_an_unread_calendar_not_an_empty_one():
    unread = ps.assemble_inputs({"events": None}, None, None, None)
    assert unread["events"] == [] and unread["events_unread"] is True
    none_today = ps.assemble_inputs({"events": []}, None, None, None)
    assert "events_unread" not in none_today and none_today["events"] == []
    absent = ps.assemble_inputs({"futures": []}, None, None, None)
    assert "events_unread" not in absent


def test_stance_prompt_says_unread_not_no_events():
    unread = ps.format_user_prompt(ps.assemble_inputs({"events": None}, None, None, None))
    assert "Today's macro events: UNKNOWN" in unread and "couldn't be read" in unread
    assert "unread" in unread
    listed = ps.format_user_prompt(ps.assemble_inputs(
        {"events": [{"event": "CPI", "time": "8:30", "impact": "HIGH"}]}, None, None, None))
    assert "Today's macro events: CPI (8:30, impact: HIGH)" in listed and "UNKNOWN" not in listed
    quiet = ps.format_user_prompt(ps.assemble_inputs({"events": []}, None, None, None))
    assert "macro events" not in quiet


# ------------------------------------------------------------------ app.py wiring pins

def test_app_sets_macro_unread_on_both_brief_build_paths():
    assert _APP.count('_sell_inputs["macro_unread"] = _macro_events is None') == 2
    hit = _APP.index('_macro_events      = _b["_macro_events"]')
    first = _APP.index('_sell_inputs["macro_unread"] = _macro_events is None')
    assert hit < first < _APP.index("sell_inputs     = _sell_inputs,")
    # the MISS path assigns after the macro load and before its Brief build
    miss_load = _APP.index("st.session_state[_mc_day_key] = _macro_events")
    second = _APP.index('_sell_inputs["macro_unread"] = _macro_events is None', first + 10)
    assert miss_load < second


def test_app_premarket_events_keep_none_and_render_the_unread_text():
    assert '_pm["events"] = None if _macro_events is None else [' in _APP
    assert '_pm["events"] = [] if _macro_events is None' not in _APP
    assert 'if _pm["events"] is None:' in _APP
    assert _APP.count("sell_check_notice.MACRO_CALENDAR_UNREAD_CHIP") == 2   # both strips
    assert scn.MACRO_CALENDAR_UNREAD_CHIP == "Macro calendar couldn't be read"


def test_app_stance_cache_key_separates_an_unread_calendar():
    assert '+ ("__unread" if _pm["events"] is None else "")' in _APP
    assert '_pms_cache_key = (f"_pm_stance__{_pms_today_key}__{_pms_model}"' in _APP


def test_app_upcoming_catalysts_strip_shows_the_unread_chip():
    assert "elif _macro_events is None:" in _APP


def test_app_synth_schema_version_is_bumped_with_its_reason():
    line = next(l for l in _APP.splitlines() if "_SYNTH_SCHEMA_VER =" in l)
    assert "_SYNTH_SCHEMA_VER = 69" in line and "AtRiskBriefSilent" in line
    assert "was 62:" in line


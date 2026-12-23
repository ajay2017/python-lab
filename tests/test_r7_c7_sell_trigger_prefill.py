"""R7 C7: sell_trigger_prefill — the pre-filled SELL trigger text and the save-time guard."""

from datetime import date, datetime

import pytest

from stock_analyzer import sell_trigger_prefill as stp
from stock_analyzer.broker_qty_check import REVIEW_TRIM_TYPES

TODAY = date(2026, 12, 11)


def _calls(item, tk="AAPL"):
    return {tk: item}


@pytest.mark.parametrize("kind,text", [
    ("stop_breach", "Sell trigger: stop breach"),
    ("deterioration_exit", "Sell trigger: deterioration EXIT"),
    ("deterioration_trim", "Sell trigger: deterioration TRIM"),
    ("risk_off_derisk", "Sell trigger: risk-off trim"),
    ("sell_signal", "Sell signal (composite)"),
])
def test_act_kind_mapping(kind, text):
    got = stp.default_for_sell("AAPL", TODAY, TODAY, _calls({"kind": kind}), True)
    assert got == text


@pytest.mark.parametrize("typ", sorted(REVIEW_TRIM_TYPES))
def test_review_trim_types_map_to_the_brief_trim_label(typ):
    got = stp.default_for_sell("AAPL", TODAY, TODAY,
                               _calls({"action": {"type": typ}}), True)
    assert got == "Sell trigger: Brief trim" == stp.BRIEF_TRIM_LABEL


def test_the_three_review_trim_types_are_the_expected_ones():
    assert REVIEW_TRIM_TYPES == {"TRIM_TO_TARGET", "TRIM_AND_TIGHTEN", "PROTECTIVE_TRIM"}


@pytest.mark.parametrize("item", [
    {"kind": "premortem_triggered"}, {"kind": "critical_news"}, {"kind": ""},
    {"kind": None}, {"kind": 5}, {},
    {"action": {"type": "WATCH"}}, {"action": {"type": "TIGHTEN_ONLY"}},
    {"action": "TRIM_TO_TARGET"}, {"action": {"type": None}}, {"action": None},
    None, "stop_breach", 5, [],
])
def test_unknown_or_malformed_item_gives_none(item):
    assert stp.default_for_sell("AAPL", TODAY, TODAY, _calls(item), True) is None


@pytest.mark.parametrize("item", [
    {"kind": "risk"},
    {"kind": "risk", "action": {"type": "TRIM_TO_TARGET"}},
    {"kind": "risk", "ticker": "AAPL", "flag": {"sector": "Technology"}},
])
def test_an_act_risk_card_never_maps(item):
    # Its ticker is an attribution (a sector Hard Cap card names the sector's largest
    # holding), not a sale of that name: the SELL falls back to the composite text.
    assert stp.default_for_sell("AAPL", TODAY, TODAY, _calls(item), True) is None
    assert _pf_risk_fallback(item) == "Hold · Score 55/100"
    assert "Sell trigger: risk limit" not in stp._PREFILL_TEXTS_LOWER
    assert "sell trigger: risk limit" not in stp._PREFILL_TEXTS_LOWER


def _pf_risk_fallback(item):
    return stp.prefill_for("SELL", "AAPL", TODAY, TODAY, _calls(item), True,
                           "Hold · Score 55/100")


def test_a_stale_risk_limit_text_is_still_dropped_off_a_buy():
    # Any "Sell trigger" prefix is dropped on a BUY / backdated trade, mapped or not.
    assert stp.keep_at_save("Sell trigger: risk limit", "BUY", TODAY, TODAY) is False


def test_stale_reduce_cache_gives_none():
    for fresh in (False, None, "yes", 1, 0):
        assert stp.default_for_sell("AAPL", TODAY, TODAY,
                                    _calls({"kind": "stop_breach"}), fresh) is None


def test_backdated_or_future_trade_gives_none():
    c = _calls({"kind": "stop_breach"})
    assert stp.default_for_sell("AAPL", date(2026, 12, 10), TODAY, c, True) is None
    assert stp.default_for_sell("AAPL", date(2026, 12, 12), TODAY, c, True) is None


def test_dates_accept_date_datetime_or_iso_text():
    c = _calls({"kind": "stop_breach"})
    want = "Sell trigger: stop breach"
    assert stp.default_for_sell("AAPL", "2026-12-11", TODAY, c, True) == want
    assert stp.default_for_sell("AAPL", TODAY, "2026-12-11", c, True) == want
    assert stp.default_for_sell("AAPL", datetime(2026, 12, 11, 9, 30), TODAY, c, True) == want
    assert stp.default_for_sell("AAPL", "2026-12-11T09:30:00", "2026-12-11", c, True) == want
    assert stp.default_for_sell("AAPL", "2026-12-10", "2026-12-11", c, True) is None


@pytest.mark.parametrize("bad", [None, "", "garbage", 5, "2026-13-45", []])
def test_unreadable_dates_give_none(bad):
    c = _calls({"kind": "stop_breach"})
    assert stp.default_for_sell("AAPL", bad, TODAY, c, True) is None
    assert stp.default_for_sell("AAPL", TODAY, bad, c, True) is None


def test_ticker_case_and_space_are_normalised_and_other_names_ignored():
    c = _calls({"kind": "stop_breach"}, tk="AAPL")
    assert stp.default_for_sell("aapl", TODAY, TODAY, c, True) == "Sell trigger: stop breach"
    assert stp.default_for_sell(" AaPl ", TODAY, TODAY, c, True) == "Sell trigger: stop breach"
    assert stp.default_for_sell("MSFT", TODAY, TODAY, c, True) is None


@pytest.mark.parametrize("calls", [None, [], "x", 5, {}, {"AAPL": None}])
def test_malformed_reduce_calls_give_none(calls):
    assert stp.default_for_sell("AAPL", TODAY, TODAY, calls, True) is None


@pytest.mark.parametrize("tk", [None, "", "  ", 5, ["AAPL"]])
def test_malformed_ticker_gives_none(tk):
    assert stp.default_for_sell(tk, TODAY, TODAY, _calls({"kind": "stop_breach"}), True) is None


def test_constants():
    assert stp.SELL_TRIGGER_PREFIX == "Sell trigger"
    assert stp.BRIEF_TRIM_LABEL.startswith(stp.SELL_TRIGGER_PREFIX)


# ── keep_at_save ─────────────────────────────────────────────────────────────

YESTERDAY = date(2026, 12, 10)
TRIGGER = "Sell trigger: stop breach"


def test_sell_dated_today_keeps_a_trigger_text():
    assert stp.keep_at_save(TRIGGER, "SELL", TODAY, TODAY) is True
    assert stp.keep_at_save(TRIGGER, "sell", "2026-12-11", TODAY) is True
    assert stp.keep_at_save(stp.BRIEF_TRIM_LABEL, "SELL", TODAY, TODAY) is True


def test_backdated_sell_drops_a_trigger_text():
    assert stp.keep_at_save(TRIGGER, "SELL", YESTERDAY, TODAY) is False


def test_buy_drops_a_trigger_text_whatever_the_date():
    assert stp.keep_at_save(TRIGGER, "BUY", TODAY, TODAY) is False
    assert stp.keep_at_save(TRIGGER, "BUY", YESTERDAY, TODAY) is False


@pytest.mark.parametrize("text", [TRIGGER.upper(), TRIGGER.lower(), "  " + TRIGGER,
                                  "Sell trigger"])
def test_prefix_match_is_case_insensitive(text):
    assert stp.keep_at_save(text, "BUY", TODAY, TODAY) is False
    assert stp.keep_at_save(text, "SELL", TODAY, TODAY) is True


@pytest.mark.parametrize("text", ["Composite: Buy · Score 80/100",
                                  "", "my own words", "Not a Sell trigger: x", None, 5])
@pytest.mark.parametrize("action,d", [("SELL", TODAY), ("SELL", YESTERDAY),
                                      ("BUY", TODAY), ("BUY", YESTERDAY), (None, None)])
def test_non_trigger_text_is_always_kept(text, action, d):
    assert stp.keep_at_save(text, action, d, TODAY) is True


@pytest.mark.parametrize("action", [None, "", "HOLD", 5])
def test_trigger_text_with_unknown_action_is_dropped(action):
    assert stp.keep_at_save(TRIGGER, action, TODAY, TODAY) is False


@pytest.mark.parametrize("d", [None, "", "junk", 5])
def test_trigger_text_with_unreadable_date_is_dropped(d):
    assert stp.keep_at_save(TRIGGER, "SELL", d, TODAY) is False
    assert stp.keep_at_save(TRIGGER, "SELL", TODAY, d) is False


# Every text default_for_sell can produce is dropped off a SELL-today, including the
# one without the "Sell trigger" prefix ("Sell signal (composite)"): on a BUY marked
# followed it is what the E3 audit counts (signal_seen ILIKE '%sell%', not '%buy%').
_ALL_PRODUCED = sorted(set(stp._TEXT_BY_KIND.values()) | {stp.BRIEF_TRIM_LABEL})


@pytest.mark.parametrize("text", _ALL_PRODUCED)
@pytest.mark.parametrize("variant", [str, str.upper, str.lower, lambda t: f"  {t} "])
def test_every_producible_text_is_sell_today_only(text, variant):
    t = variant(text)
    assert stp.keep_at_save(t, "SELL", TODAY, TODAY) is True
    assert stp.keep_at_save(t, "SELL", YESTERDAY, TODAY) is False
    assert stp.keep_at_save(t, "BUY", TODAY, TODAY) is False
    assert stp.keep_at_save(t, "BUY", YESTERDAY, TODAY) is False


def test_the_producible_texts_cover_the_whole_mapping():
    assert "Sell signal (composite)" in _ALL_PRODUCED
    assert "Sell signal before earnings" in _ALL_PRODUCED      # SellSignalEitherOr: the exit kind
    assert len(_ALL_PRODUCED) == 7


def test_a_staged_log_this_trim_text_survives_a_sell_today():
    staged = (stp.BRIEF_TRIM_LABEL + ": Trim to target: NVDA is 31% of the book")[:140]
    assert staged.startswith("Sell trigger")
    assert stp.keep_at_save(staged, "SELL", TODAY, TODAY) is True
    assert stp.keep_at_save(staged, "SELL", YESTERDAY, TODAY) is False


# ── signal_seen_for_save: the record-building step ───────────────────────────

@pytest.mark.parametrize("text,action,d,want", [
    ("Sell trigger: stop breach", "SELL", TODAY, "Sell trigger: stop breach"),
    ("  Sell trigger: stop breach ", "SELL", TODAY, "Sell trigger: stop breach"),
    ("Sell trigger: stop breach", "SELL", YESTERDAY, None),
    ("Sell trigger: stop breach", "BUY", TODAY, None),
    ("Sell signal (composite)", "BUY", TODAY, None),
    ("Sell signal (composite)", "SELL", YESTERDAY, None),
    ("Sell signal (composite)", "SELL", TODAY, "Sell signal (composite)"),
    ("Buy · Score 80/100", "BUY", TODAY, "Buy · Score 80/100"),
    ("Buy · Score 80/100", "SELL", YESTERDAY, "Buy · Score 80/100"),
    ("", "SELL", TODAY, None), ("   ", "BUY", TODAY, None), (None, "SELL", TODAY, None),
    (5, "SELL", TODAY, None),
])
def test_signal_seen_for_save(text, action, d, want):
    assert stp.signal_seen_for_save(text, action, d, TODAY) == want


# ── prefill_for: the whole pre-fill decision ─────────────────────────────────

COMP = "Hold · Score 55/100"


def _pf(action, d, calls=None, fresh=True, comp=COMP, tk="AAPL"):
    return stp.prefill_for(action, tk, d, TODAY,
                           calls if calls is not None else _calls({"kind": "stop_breach"}),
                           fresh, comp)


def test_prefill_sell_today_with_a_fresh_call_uses_the_call():
    assert _pf("SELL", TODAY) == "Sell trigger: stop breach"


def test_prefill_sell_today_without_a_usable_call_falls_back_to_the_composite():
    assert _pf("SELL", TODAY, fresh=False) == COMP
    assert _pf("SELL", TODAY, calls={}) == COMP
    assert _pf("SELL", TODAY, calls={"AAPL": {"kind": "premortem_triggered"}}) == COMP
    assert _pf("SELL", TODAY, tk="MSFT") == COMP


def test_prefill_buy_today_is_the_composite_never_a_sell_text():
    assert _pf("BUY", TODAY) == COMP


@pytest.mark.parametrize("action", ["SELL", "BUY"])
def test_prefill_backdated_is_blank(action):
    assert _pf(action, YESTERDAY) == ""
    assert _pf(action, "2026-12-10") == ""


def test_prefill_unpicked_date_keeps_todays_behaviour():
    assert _pf("BUY", None) == COMP
    assert _pf("SELL", None) == COMP


@pytest.mark.parametrize("comp", [None, 5, ""])
def test_prefill_malformed_composite_is_blank(comp):
    assert _pf("BUY", TODAY, comp=comp) == ""


# ── the app wiring (source tests: no test imports app.py) ────────────────────

def _app_src():
    import pathlib
    return (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def test_the_save_path_writes_signal_seen_through_the_guard():
    src = _app_src()
    assert "_signal_seen_final = sell_trigger_prefill.signal_seen_for_save(" in src
    assert '"signal_seen":      _signal_seen_final,' in src
    assert "signal_seen=_signal_seen_final," in src
    # no other save still writes the raw widget text as signal_seen
    assert '"signal_seen":      (st.session_state.get("_tj_signal_seen")' not in src
    assert 'signal_seen=(st.session_state.get("_tj_signal_seen")' not in src


def test_the_prefill_goes_through_prefill_for():
    assert "sell_trigger_prefill.prefill_for(" in _app_src()


def test_both_home_trim_buttons_stage_the_brief_trim_prefix():
    src = _app_src()
    assert src.count("sell_trigger_prefill.BRIEF_TRIM_LABEL") >= 2
    assert 'signal_context=(f"{_act_label}: {_act_text}")[:140]' not in src


# ── reduce_fresh ─────────────────────────────────────────────────────────────

from stock_analyzer import coord_freshness  # noqa: E402


@pytest.mark.parametrize("state,offline,fresh,want", [
    ("ready", False, coord_freshness.FRESH, True),
    ("ready", None, coord_freshness.FRESH, True),
    ("ready", True, coord_freshness.FRESH, False),
    ("ready", False, coord_freshness.STALE, False),
    ("ready", False, coord_freshness.ABSENT, False),
    ("ready", False, None, False),
    ("offline", False, coord_freshness.FRESH, False),
    ("missing", False, coord_freshness.FRESH, False),
    (None, False, coord_freshness.FRESH, False),
])
def test_reduce_fresh(state, offline, fresh, want):
    assert stp.reduce_fresh(state, offline, fresh) is want


# ── staged_context ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,label", [
    ("stop_breach", "Sell trigger: stop breach"),
    ("deterioration_exit", "Sell trigger: deterioration EXIT"),
])
def test_staged_context_prefixes_the_mapped_label(kind, label):
    assert stp.staged_context(kind, "Sell 10 sh at the open") == f"{label}: Sell 10 sh at the open"
    assert stp.keep_at_save(stp.staged_context(kind, "x"), "SELL", TODAY, TODAY) is True


def test_staged_context_caps_after_the_prefix():
    out = stp.staged_context("stop_breach", "x" * 500)
    assert len(out) == 140 and out.startswith("Sell trigger: stop breach: ")


@pytest.mark.parametrize("kind", [None, "", "risk", "unknown", 5])
def test_staged_context_unmapped_kind_is_the_directive_alone(kind):
    assert stp.staged_context(kind, "Directive text") == "Directive text"
    assert len(stp.staged_context(kind, "y" * 300)) == 140


@pytest.mark.parametrize("directive", [None, 5, []])
def test_staged_context_malformed_directive(directive):
    assert stp.staged_context("stop_breach", directive) == "Sell trigger: stop breach: "
    assert stp.staged_context(None, directive) == ""


def test_the_log_this_sell_button_stages_through_staged_context():
    src = _app_src()
    assert "sell_trigger_prefill.staged_context(" in src
    assert src.count("sell_trigger_prefill.BRIEF_TRIM_LABEL") >= 2


# ── drop_notice ──────────────────────────────────────────────────────────────

NOTICE = ("This sell-trigger text is kept only on a sell dated today, so it will be "
          "saved blank; put it in Notes if you want it on record.")


def test_drop_notice_text():
    assert stp.DROP_NOTICE == NOTICE


@pytest.mark.parametrize("text,action,d,want", [
    (TRIGGER, "SELL", TODAY, None),
    (TRIGGER, "SELL", YESTERDAY, NOTICE),
    (TRIGGER, "BUY", TODAY, NOTICE),
    ("Sell signal (composite)", "BUY", TODAY, NOTICE),
    ("Sell signal (composite)", "SELL", TODAY, None),
    ("Composite: Hold · Score 55/100", "BUY", TODAY, None),
    ("Composite: Hold · Score 55/100", "SELL", YESTERDAY, None),
    ("", "BUY", TODAY, None), ("   ", "BUY", TODAY, None), (None, "BUY", TODAY, None),
    (5, "BUY", TODAY, None),
    (TRIGGER, "SELL", None, NOTICE),
])
def test_drop_notice_matrix(text, action, d, want):
    assert stp.drop_notice(text, action, d, TODAY) == want


def test_the_notice_is_rendered_outside_the_collapsed_expander():
    src = _app_src()
    call = "sell_trigger_prefill.drop_notice("
    assert call in src
    i = src.index(call)
    exp = src.rindex('with st.expander("📋 Decision Context', 0, i)
    between = src[exp:i]
    # the expander's body ended before the notice: the notice's own block starts at a
    # lower indent than the expander's contents
    line_start = src.rfind("\n", 0, src.rindex("_dc_drop_note =", 0, i + 200)) + 1
    indent = len(src[line_start:]) - len(src[line_start:].lstrip(" "))
    assert indent == 8, indent
    assert "st.caption(_dc_drop_note)" in src[i:i + 400]


def test_the_composite_fallback_and_help_text_are_labelled():
    src = _app_src()
    assert 'f"Composite: {_dc_sig} · Score ' in src
    assert "On a sell dated today: the active sell trigger for this name" in src
    assert "Auto-filled from current portfolio signal if held" not in src


def test_signal_seen_is_escaped_in_the_pattern_library_cards():
    src = _app_src()
    assert "{_safe_text(_cd['signal_seen'])}" in src
    assert "{_safe_text(_go_item['signal_seen'])}" in src
    assert "{_cd['signal_seen']}" not in src
    assert "{_go_item['signal_seen']}" not in src

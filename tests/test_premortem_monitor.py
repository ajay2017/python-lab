"""Regression tests for stock_analyzer/premortem_monitor.py — Pre-Commitment
Enforcement (docs/plans/premortem-enforcement.md). Covers the LLM extraction
helper (_parse_trigger, extract_trigger — with a fake anthropic module, same
pattern as test_news_intelligence.py's _install_fake_anthropic, since the dev
venv has no anthropic installed) and the pure, zero-LLM-cost daily check
(detect_premortem_triggers), including the three false-trigger classes the
2026-08-03 Opus design review caught: stock-split staleness, sell-then-rebuy
lot mis-attribution, and "ever crossed since BUY" stale nags.
"""
import sys
import types
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import premortem_monitor as pm

pytestmark = pytest.mark.fast


# ── fake anthropic module helper (mirrors test_news_intelligence.py) ────────

class _FakeBlock:
    type = "text"
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)] if text is not None else []


class _FakeMessages:
    def __init__(self, response_text=None, raise_exc=None):
        self._response_text = response_text
        self._raise_exc = raise_exc

    def create(self, **kwargs):
        if self._raise_exc is not None:
            raise self._raise_exc
        return _FakeResponse(self._response_text)


class _FakeClient:
    def __init__(self, response_text=None, raise_exc=None, **kwargs):
        self.messages = _FakeMessages(response_text, raise_exc)


def _install_fake_anthropic(response_text=None, raise_exc=None):
    fake_mod = types.ModuleType("anthropic")
    fake_mod.Anthropic = lambda **kwargs: _FakeClient(response_text, raise_exc)
    sys.modules["anthropic"] = fake_mod


@pytest.fixture(autouse=True)
def _cleanup_fake_anthropic():
    yield
    sys.modules.pop("anthropic", None)


def _hist(prices, start="2024-01-01"):
    idx = pd.date_range(start=start, periods=len(prices), freq="D")
    return pd.DataFrame({"Close": prices}, index=idx)


# ── _parse_trigger ───────────────────────────────────────────────────────────

def test_parse_trigger_fenced_reply_with_trailing_explanation_not_checkable():
    # Exact shape seen live on Haiku 4.5 (2026-11-01, 13 trades): a fenced object,
    # then prose. It used to fail json.loads on the trailing text.
    reply = ('```json\n{"checkable": false, "direction": null, "price_level": null}\n```\n\n'
             'This commitment describes a qualitative condition (earnings guidance revision) '
             'with no explicit numeric price level stated.')
    assert pm._parse_trigger(reply) == {"checkable": False, "direction": None, "price_level": None}


def test_parse_trigger_fenced_checkable_with_trailing_text_keeps_the_price():
    # The harmful case: a real price followed by commentary must not be dropped
    # (dropping it loses the R-Multiple declared stop).
    reply = ('```json\n{"checkable": true, "direction": "below", "price_level": 244.01}\n```\n\n'
             'The investor states an explicit exit below $244.01 {closing basis}.')
    assert pm._parse_trigger(reply) == {"checkable": True, "direction": "below",
                                        "price_level": 244.01}


def test_parse_trigger_prose_before_and_after_the_object():
    reply = 'Here it is: {"checkable": true, "direction": "above", "price_level": 52.25} done.'
    assert pm._parse_trigger(reply)["price_level"] == 52.25


def test_parse_trigger_echoed_prompt_examples_before_a_different_answer_is_refused():
    # The system prompt shows these two example objects. A reply that echoes them
    # and then answers must NOT be saved as the example's fabricated $150 stop.
    reply = ('Format: {"checkable": true, "direction": "below", "price_level": 150.0} or '
             '{"checkable": false, "direction": null, "price_level": null}\n'
             'Answer: {"checkable": false, "direction": null, "price_level": null}')
    assert pm._parse_trigger(reply) is None


def test_parse_trigger_echoed_example_plus_malformed_answer_is_refused():
    # Reviewer probe 2026-11-01: the example is the only object that decodes.
    reply = ('Format: {"checkable": true, "direction": "below", "price_level": 150.0} '
             'Answer: {"checkable": false, direction: null}')
    assert pm._parse_trigger(reply) is None


def test_parse_trigger_two_disagreeing_objects_is_refused():
    reply = ('{"checkable": true, "direction": "below", "price_level": 150.0}\n'
             'Correction: {"checkable": true, "direction": "below", "price_level": 140.0}')
    assert pm._parse_trigger(reply) is None


def test_parse_trigger_identical_repeated_answer_is_accepted():
    obj = '{"checkable": true, "direction": "above", "price_level": 410.0}'
    assert pm._parse_trigger(f"{obj}\nFinal: {obj}") == {
        "checkable": True, "direction": "above", "price_level": 410.0}


def test_parse_trigger_prompt_example_appears_in_the_real_answer_only_once():
    # A genuine $150 trigger (the same value as the prompt's example) is fine.
    assert pm._parse_trigger(
        '```json\n{"checkable": true, "direction": "below", "price_level": 150.0}\n```'
    )["price_level"] == 150.0


def test_parse_trigger_no_object_or_broken_object_is_none():
    assert pm._parse_trigger("no json here") is None
    assert pm._parse_trigger('```json\n{"checkable": tru\n```') is None


def test_parse_trigger_checkable_below():
    result = pm._parse_trigger('{"checkable": true, "direction": "below", "price_level": 150.0}')
    assert result == {"checkable": True, "direction": "below", "price_level": 150.0}


def test_parse_trigger_checkable_above():
    result = pm._parse_trigger('{"checkable": true, "direction": "above", "price_level": 42.5}')
    assert result == {"checkable": True, "direction": "above", "price_level": 42.5}


def test_parse_trigger_not_checkable():
    result = pm._parse_trigger('{"checkable": false, "direction": null, "price_level": null}')
    assert result == {"checkable": False, "direction": None, "price_level": None}


def test_parse_trigger_strips_markdown_fence():
    result = pm._parse_trigger('```json\n{"checkable": true, "direction": "below", "price_level": 10}\n```')
    assert result == {"checkable": True, "direction": "below", "price_level": 10.0}


def test_parse_trigger_garbage_text_returns_none():
    assert pm._parse_trigger("not json at all") is None


def test_parse_trigger_empty_returns_none():
    assert pm._parse_trigger("") is None
    assert pm._parse_trigger(None) is None


def test_parse_trigger_bad_direction_returns_none():
    assert pm._parse_trigger('{"checkable": true, "direction": "sideways", "price_level": 10}') is None


def test_parse_trigger_negative_price_returns_none():
    assert pm._parse_trigger('{"checkable": true, "direction": "below", "price_level": -5}') is None


def test_parse_trigger_missing_checkable_key_returns_none():
    assert pm._parse_trigger('{"direction": "below", "price_level": 10}') is None


def test_parse_trigger_non_bool_checkable_returns_none():
    assert pm._parse_trigger('{"checkable": "yes", "direction": "below", "price_level": 10}') is None


# ── extract_trigger ──────────────────────────────────────────────────────────

def test_extract_trigger_no_api_key_returns_none():
    assert pm.extract_trigger("if it breaks $150", api_key="") is None


def test_extract_trigger_empty_commitment_returns_none():
    assert pm.extract_trigger("   ", api_key="fake-key") is None


def test_extract_trigger_success_checkable():
    _install_fake_anthropic('{"checkable": true, "direction": "below", "price_level": 150.0}')
    result = pm.extract_trigger("I'll exit if it breaks $150", api_key="fake-key")
    assert result == {"checkable": True, "direction": "below", "price_level": 150.0}


def test_extract_trigger_success_not_checkable():
    _install_fake_anthropic('{"checkable": false, "direction": null, "price_level": null}')
    result = pm.extract_trigger("If Q3 guidance disappoints", api_key="fake-key")
    assert result == {"checkable": False, "direction": None, "price_level": None}


def test_extract_trigger_api_exception_returns_none():
    _install_fake_anthropic(raise_exc=RuntimeError("API down"))
    assert pm.extract_trigger("if it breaks $150", api_key="fake-key") is None


def test_extract_trigger_malformed_response_returns_none():
    _install_fake_anthropic("this is not JSON")
    assert pm.extract_trigger("if it breaks $150", api_key="fake-key") is None


# ── detect_premortem_triggers ───────────────────────────────────────────────

def _buy_row(ticker, trigger_price, direction, traded_at="2024-01-01T10:00:00Z"):
    return {
        "id": 1, "ticker": ticker, "action": "BUY", "shares": 10,
        "traded_at": traded_at,
        "premortem_trigger_price": trigger_price,
        "premortem_trigger_direction": direction,
    }


def test_detect_active_below_trigger():
    trades = pd.DataFrame([_buy_row("AAA", 150.0, "below")])
    held_data = {"AAA": {"df": _hist([160, 155, 140, 130, 125])}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert len(result) == 1
    r = result[0]
    assert r["ticker"] == "AAA"
    assert r["trigger_price"] == 150.0
    assert r["current_price"] == 125.0
    assert r["first_breach_date"] == date(2024, 1, 3)
    assert r["days_since"] == 2


def test_detect_never_fires_same_day_as_buy_even_if_todays_close_is_already_beyond():
    """2026-08-04 audit finding: the BUY date's own price row must be excluded
    from the breach scan, even when it's the only row and already crosses the
    trigger — otherwise a live/intraday quote labelled with today's date could
    fire the Act Today card on the very day the commitment was made."""
    trades = pd.DataFrame([_buy_row("EEE", 150.0, "below", traded_at="2024-01-05T10:00:00Z")])
    held_data = {"EEE": {"df": _hist([140], start="2024-01-05")}}  # already below 150, buy day only
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert result == []


def test_detect_recovered_trigger_is_self_resolving():
    """Blocking finding #3: a dip that recovers must stop firing, not nag forever."""
    trades = pd.DataFrame([_buy_row("AAA", 150.0, "below")])
    held_data = {"AAA": {"df": _hist([160, 155, 140, 130, 200])}}  # recovered on day 5
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert result == []


def test_detect_active_above_trigger():
    trades = pd.DataFrame([_buy_row("BBB", 50.0, "above")])
    held_data = {"BBB": {"df": _hist([40, 45, 55, 60, 65])}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert len(result) == 1
    assert result[0]["direction"] == "above"


def test_detect_not_checkable_is_skipped():
    trades = pd.DataFrame([_buy_row("CCC", None, "not_checkable")])
    held_data = {"CCC": {"df": _hist([10, 5, 3, 2, 1])}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert result == []


def test_detect_not_yet_extracted_is_skipped():
    """direction=None (both columns NULL) means extraction hasn't run / failed
    — must never be confused with 'not_checkable'."""
    trades = pd.DataFrame([_buy_row("CCC", None, None)])
    held_data = {"CCC": {"df": _hist([10, 5, 3, 2, 1])}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert result == []


def test_detect_split_adjusts_trigger_price():
    """Blocking finding #1: a 2:1 split must halve the stored trigger price
    before comparison, or a stale pre-split price permanently misfires."""
    trades = pd.DataFrame([
        _buy_row("DDD", 150.0, "below"),
        {"id": 2, "ticker": "DDD", "action": "SPLIT", "shares": 20,
         "traded_at": "2024-01-03T10:00:00Z"},
    ])
    held_data = {"DDD": {"df": _hist([150, 148, 76, 74, 70])}}  # post-split prices
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert len(result) == 1
    assert result[0]["trigger_price"] == pytest.approx(75.0)


def test_detect_sell_then_rebuy_uses_new_lot_not_old_commitment():
    """Blocking finding #2: a closed lot's commitment must never be
    resurfaced against a brand-new position on the same ticker."""
    trades = pd.DataFrame([
        _buy_row("EEE", 100.0, "below", traded_at="2024-01-01T10:00:00Z"),
        {"id": 2, "ticker": "EEE", "action": "SELL", "shares": 10,
         "traded_at": "2024-01-05T10:00:00Z"},
        _buy_row("EEE", 300.0, "below", traded_at="2024-01-10T10:00:00Z"),
    ])
    # New lot's trigger (300) is active; old lot's trigger (100) must not apply.
    held_data = {"EEE": {"df": _hist([310, 305, 295, 290, 280], start="2024-01-10")}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 14))
    assert len(result) == 1
    assert result[0]["trigger_price"] == 300.0


def test_detect_no_open_lots_returns_empty():
    trades = pd.DataFrame([
        _buy_row("FFF", 100.0, "below"),
        {"id": 2, "ticker": "FFF", "action": "SELL", "shares": 10,
         "traded_at": "2024-01-05T10:00:00Z"},
    ])
    held_data = {"FFF": {"df": _hist([90, 85, 80])}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 10))
    assert result == []


def test_detect_no_ddl_applied_returns_empty_not_error():
    """The DDL-not-yet-applied case: columns simply don't exist on trades_df."""
    trades = pd.DataFrame([{"id": 1, "ticker": "GGG", "action": "BUY", "shares": 10,
                             "traded_at": "2024-01-01T10:00:00Z"}])
    held_data = {"GGG": {"df": _hist([10, 9, 8])}}
    result = pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))
    assert result == []


def test_detect_no_trades_df_returns_empty():
    assert pm.detect_premortem_triggers(None, {"AAA": {"df": _hist([10])}}, date(2024, 1, 1)) == []
    assert pm.detect_premortem_triggers(pd.DataFrame(), {"AAA": {}}, date(2024, 1, 1)) == []


def test_detect_no_held_data_returns_empty():
    trades = pd.DataFrame([_buy_row("AAA", 150.0, "below")])
    assert pm.detect_premortem_triggers(trades, None, date(2024, 1, 5)) == []
    assert pm.detect_premortem_triggers(trades, {}, date(2024, 1, 5)) == []


def test_detect_ticker_missing_from_held_data_is_skipped():
    trades = pd.DataFrame([_buy_row("AAA", 150.0, "below")])
    held_data = {"ZZZ": {"df": _hist([10, 9, 8])}}  # AAA not present
    assert pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5)) == []


def test_detect_empty_price_history_is_skipped():
    trades = pd.DataFrame([_buy_row("AAA", 150.0, "below")])
    held_data = {"AAA": {"df": pd.DataFrame({"Close": []})}}
    assert pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5)) == []


# ── in-text price check (trigger_price_check, owner U1-U4, 2026-11-01) ──────

class _Reply:
    def __init__(self, text):
        self.text = text
        self.ok = True


def _stub_complete(monkeypatch, text):
    monkeypatch.setattr(pm.llm, "complete", lambda *a, **k: _Reply(text))


_ECHO = '{"checkable": true, "direction": "below", "price_level": 150.0}'


def test_echoed_example_on_a_qualitative_commitment_is_refused(monkeypatch):
    _stub_complete(monkeypatch, _ECHO)
    text = "If guidance disappoints, I'm wrong"
    assert pm.extract_trigger(text, "k") is None
    out = pm.extract_trigger_outcome(text, "k")
    assert out["refused_price"] == 150.0 and out["refused_direction"] == "below"
    assert out["trigger"] is None
    assert out["raw"] == {"checkable": True, "direction": "below", "price_level": 150.0}


def test_price_written_in_the_commitment_is_accepted(monkeypatch):
    _stub_complete(monkeypatch, _ECHO)
    out = pm.extract_trigger_outcome("I'm wrong if it closes below $150", "k")
    assert out["trigger"] == out["raw"] == {
        "checkable": True, "direction": "below", "price_level": 150.0}
    assert out["refused_price"] is None and out["refused_direction"] is None


def test_a_percent_is_not_a_price(monkeypatch):
    _stub_complete(monkeypatch, '{"checkable": true, "direction": "below", "price_level": 15.0}')
    out = pm.extract_trigger_outcome("I'm wrong if it falls 15% from here", "k")
    assert out["trigger"] is None and out["refused_price"] == 15.0


def test_not_checkable_and_failure_paths_are_unchanged(monkeypatch):
    _stub_complete(monkeypatch, '{"checkable": false, "direction": null, "price_level": null}')
    out = pm.extract_trigger_outcome("If guidance disappoints", "k")
    assert out["trigger"] == out["raw"] == {"checkable": False, "direction": None, "price_level": None}
    assert out["refused_price"] is None
    _stub_complete(monkeypatch, "not json")
    assert pm.extract_trigger_outcome("below $150", "k") == {
        "raw": None, "trigger": None, "refused_price": None, "refused_direction": None}
    assert pm.extract_trigger_outcome("below $150", "") == {
        "raw": None, "trigger": None, "refused_price": None, "refused_direction": None}

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(pm.llm, "complete", boom)
    assert pm.extract_trigger("below $150", "k") is None


def test_refusal_log_has_the_price_but_never_the_text(monkeypatch, caplog):
    _stub_complete(monkeypatch, _ECHO)
    with caplog.at_level("WARNING"):
        pm.extract_trigger("my secret thesis words", "k")
    assert "[premortem] trigger refused: $150.00 not in commitment" in caplog.text
    assert "secret" not in caplog.text


def test_a_stored_row_whose_price_is_not_in_its_commitment_still_fires():
    # nothing is retroactive: detect_premortem_triggers never reads the commitment
    row = _buy_row("AAA", 150.0, "below")
    row["premortem_commitment"] = "If guidance disappoints, I'm wrong"
    trades = pd.DataFrame([row])
    held_data = {"AAA": {"df": _hist([160, 155, 140, 130, 125])}}
    assert len(pm.detect_premortem_triggers(trades, held_data, date(2024, 1, 5))) == 1




@pytest.mark.parametrize("traded_at,start,today", [
    ("2024-01-01T15:00:00Z", "2024-01-01", date(2024, 1, 5)),   # 10:00 ET: same UTC and ET day
    ("2024-01-02T02:00:00Z", "2024-01-01", date(2024, 1, 5)),   # 21:00 ET Jan 1 (next UTC day)
    ("2024-07-02T00:30:00Z", "2024-07-01", date(2024, 7, 5)),   # 20:30 EDT Jul 1 (summer)
])
def test_detect_matches_the_governing_buy_by_its_et_day(traded_at, start, today):
    """R2-A fix round: the lot's `buy_date` is the ET day of the fill; the governing BUY row
    is matched on the same ET day, so a BUY after 7 PM ET (8 PM EDT) still gets its trigger
    checked (the UTC-day match silently skipped it)."""
    trades = pd.DataFrame([_buy_row("AAA", 150.0, "below", traded_at=traded_at)])
    held_data = {"AAA": {"df": _hist([160, 155, 140, 130, 125], start=start)}}
    result = pm.detect_premortem_triggers(trades, held_data, today)
    assert len(result) == 1 and result[0]["direction"] == "below"


@pytest.mark.parametrize("bad", ['NaN', 'Infinity', '-Infinity'])
def test_parse_trigger_rejects_non_finite_price(bad):
    assert pm._parse_trigger(
        '{"checkable": true, "direction": "below", "price_level": %s}' % bad) is None

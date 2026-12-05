"""
Tests for stock_analyzer/portfolio_qa.py (💬 Ask tab, 🧠 AI Insights).

Same pattern as tests/test_thesis_red_team.py: pin the None-vs-empty and
fail-open contracts, and the "never invent a value" discipline that backs
the parse/narrate prompts. The fake-anthropic-module helper (below) mirrors
tests/test_news_intelligence.py's `_install_fake_anthropic` so the real
success/parsing path (not just the except-fallback path) is exercised.
"""
import json
import sys
import types

import pandas as pd
import pytest

from stock_analyzer.portfolio_qa import (
    parse_parsed_query,
    build_parse_prompt,
    trades_in_range,
    trades_for_ticker,
    format_trades_table,
    recommendation_outcome,
    facts_to_text,
    parse_question,
    narrate_answer,
    current_holding,
    portfolio_summary,
    sector_composition,
    _VALID_INTENTS,
    _REASON_NO_TICKER,
    _resolve_company_alias,
    _nearest_analyst_coverage,
)

pytestmark = pytest.mark.fast


# ── fake anthropic module helper (mirrors test_news_intelligence.py) ────────

class _FakeBlock:
    type = "text"
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]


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


# ─── parse_parsed_query ──────────────────────────────────────────────────────

def test_parse_parsed_query_valid_trades_in_range():
    raw = json.dumps({
        "intent": "trades_in_range", "ticker": None,
        "start_date": "2026-07-20", "end_date": "2026-07-27", "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "trades_in_range"
    assert result["start_date"] == "2026-07-20"
    assert result["end_date"] == "2026-07-27"


def test_parse_parsed_query_valid_rec_outcome():
    raw = json.dumps({
        "intent": "rec_outcome", "ticker": "aapl",
        "start_date": "2026-07-20", "end_date": None, "horizon_days": 5,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "rec_outcome"
    assert result["ticker"] == "AAPL"  # uppercased
    assert result["horizon_days"] == 5


def test_parse_parsed_query_trades_in_range_missing_dates_becomes_unsupported():
    raw = json.dumps({
        "intent": "trades_in_range", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"
    assert "date" in result["reason"].lower()


def test_parse_parsed_query_rec_outcome_missing_ticker_becomes_unsupported():
    raw = json.dumps({
        "intent": "rec_outcome", "ticker": None,
        "start_date": "2026-07-20", "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"
    assert "ticker" in result["reason"].lower()


# ─── _resolve_company_alias / company-name fallback (Tier 2) ────────────────

def test_resolve_company_alias_matches_known_company_name():
    assert _resolve_company_alias("what's my position in Apple") == "AAPL"


def test_resolve_company_alias_case_insensitive():
    assert _resolve_company_alias("HOW DID MY NVIDIA TRADE GO") == "NVDA"


def test_resolve_company_alias_no_match_returns_none():
    assert _resolve_company_alias("how much did I lose on HOOD trade?") is None


def test_resolve_company_alias_empty_question_returns_none():
    assert _resolve_company_alias("") is None
    assert _resolve_company_alias(None) is None


def test_resolve_company_alias_word_boundary_no_false_positive():
    # "meta" must not fire inside an unrelated word like "metadata"
    assert _resolve_company_alias("what does this metadata field mean") is None


def test_resolve_company_alias_prefers_longer_alias_over_substring():
    # "amazon.com" and "amazon" both map to AMZN here, but this pins that the
    # longer-first ordering doesn't break matching on the shorter form alone.
    assert _resolve_company_alias("how is my amazon position doing") == "AMZN"
    assert _resolve_company_alias("how is my amazon.com position doing") == "AMZN"


def test_resolve_company_alias_excludes_low_confidence_names():
    # spacex has no real tradeable ticker (private company placeholder) —
    # must never be returned as a resolvable symbol.
    assert _resolve_company_alias("did I ever buy spacex") is None


def test_parse_parsed_query_resolves_company_alias_when_model_ticker_is_null():
    raw = json.dumps({
        "intent": "holding_lookup", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw, question="what's my position in Apple")
    assert result["intent"] == "holding_lookup"
    assert result["ticker"] == "AAPL"


def test_parse_parsed_query_alias_fallback_does_not_override_model_ticker():
    raw = json.dumps({
        "intent": "holding_lookup", "ticker": "MSFT",
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw, question="what's my position in Apple")
    assert result["ticker"] == "MSFT"


def test_parse_parsed_query_no_question_and_no_ticker_still_unsupported():
    raw = json.dumps({
        "intent": "holding_lookup", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)  # no question passed at all
    assert result["intent"] == "unsupported"
    assert result["reason"] == _REASON_NO_TICKER


def test_parse_question_resolves_company_alias_end_to_end():
    _install_fake_anthropic(json.dumps({
        "intent": "holding_lookup", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    }))
    result = parse_question("what's my position in Apple", "fake-key", "2026-09-07")
    assert result["intent"] == "holding_lookup"
    assert result["ticker"] == "AAPL"


def test_parse_parsed_query_valid_trade_lookup():
    raw = json.dumps({
        "intent": "trade_lookup", "ticker": "crwd",
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "trade_lookup"
    assert result["ticker"] == "CRWD"
    assert result["reason"] is None


def test_parse_parsed_query_trade_lookup_missing_ticker_becomes_unsupported():
    raw = json.dumps({
        "intent": "trade_lookup", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"
    assert "ticker" in result["reason"].lower()


def test_parse_parsed_query_model_supplied_unsupported_reason_is_kept():
    raw = json.dumps({
        "intent": "unsupported", "ticker": None, "start_date": None,
        "end_date": None, "horizon_days": None,
        "reason": "This asks for a portfolio-wide return, which isn't supported yet.",
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"
    assert result["reason"] == "This asks for a portfolio-wide return, which isn't supported yet."


def test_parse_parsed_query_unsupported_with_no_reason_gets_generic_fallback():
    raw = json.dumps({
        "intent": "unsupported", "ticker": None, "start_date": None,
        "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"
    assert result["reason"]  # non-empty fallback, never None/blank


def test_parse_parsed_query_valid_intents_have_no_reason():
    raw = json.dumps({
        "intent": "trade_lookup", "ticker": "AAPL",
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["reason"] is None


def test_parse_parsed_query_malformed_json_returns_none():
    assert parse_parsed_query("not json") is None


def test_parse_parsed_query_empty_string_returns_none():
    assert parse_parsed_query("") is None


def test_parse_parsed_query_invalid_intent_returns_none():
    raw = json.dumps({"intent": "delete_my_trades", "ticker": None,
                       "start_date": None, "end_date": None, "horizon_days": None})
    assert parse_parsed_query(raw) is None


def test_parse_parsed_query_not_a_dict_returns_none():
    assert parse_parsed_query(json.dumps(["not", "a", "dict"])) is None


def test_parse_parsed_query_strips_code_fences():
    raw = "```json\n" + json.dumps({
        "intent": "unsupported", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    }) + "\n```"
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"


def test_parse_parsed_query_trailing_prose_after_fence_no_closing_fence():
    # Regression test for a live production failure (2026-08-01): Haiku
    # opened a ```json fence, emitted valid JSON, then kept writing an
    # explanation afterward with NO closing fence — the old parser only
    # stripped trailing garbage when the cleaned string did NOT already
    # start with "{", so this well-formed-looking case slipped through
    # and broke json.loads on the extra prose.
    raw = (
        '```json\n{"intent": "unsupported", "ticker": null, "start_date": null, '
        '"end_date": null, "horizon_days": null}\n \n\nThe question asks about a '
        "trade on CrowdStrike (ticker: CRWD) but does not specify a date range."
    )
    result = parse_parsed_query(raw)
    assert result is not None
    assert result["intent"] == "unsupported"


def test_parse_parsed_query_trailing_prose_no_fence_at_all():
    raw = (
        '{"intent": "rec_outcome", "ticker": "CRWD", "start_date": null, '
        '"end_date": null, "horizon_days": null} — this assumes the most '
        "recent recommendation for CRWD."
    )
    result = parse_parsed_query(raw)
    assert result is not None
    assert result["intent"] == "rec_outcome"
    assert result["ticker"] == "CRWD"


def test_parse_parsed_query_invalid_date_string_treated_as_none():
    raw = json.dumps({
        "intent": "trades_in_range", "ticker": None,
        "start_date": "not-a-date", "end_date": "2026-07-27", "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    # start_date failed validation -> None -> trades_in_range requires both -> unsupported
    assert result["intent"] == "unsupported"


def test_build_parse_prompt_embeds_today():
    prompt = build_parse_prompt("2026-08-01")
    assert "2026-08-01" in prompt


# ─── build_parse_prompt — multi-turn history (item 2, complete the circle) ──

def test_build_parse_prompt_no_history_has_no_conversation_block():
    prompt = build_parse_prompt("2026-08-01", history=None)
    assert "Conversation so far" not in prompt


def test_build_parse_prompt_empty_history_has_no_conversation_block():
    prompt = build_parse_prompt("2026-08-01", history=[])
    assert "Conversation so far" not in prompt


def test_build_parse_prompt_with_history_includes_conversation_block():
    history = [{"question": "what was my trade on AAPL?", "answer": "You bought 10 shares at $200."}]
    prompt = build_parse_prompt("2026-08-01", history=history)
    assert "Conversation so far" in prompt
    assert "what was my trade on AAPL?" in prompt
    assert "You bought 10 shares" in prompt


def test_build_parse_prompt_history_bounded_to_qa_history_turns():
    from stock_analyzer.constants import QA_HISTORY_TURNS
    history = [
        {"question": f"question {i}", "answer": f"answer {i}"}
        for i in range(QA_HISTORY_TURNS + 2)
    ]
    prompt = build_parse_prompt("2026-08-01", history=history)
    # oldest entries fall outside the window and must not appear
    assert "question 0" not in prompt
    assert "question 1" not in prompt
    # most recent entry must be present
    assert f"question {QA_HISTORY_TURNS + 1}" in prompt


def test_parse_parsed_query_range_within_max_not_clamped():
    raw = json.dumps({
        "intent": "trades_in_range", "ticker": None,
        "start_date": "2026-07-01", "end_date": "2026-07-31", "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["range_clamped"] is False
    assert result["start_date"] == "2026-07-01"


def test_parse_parsed_query_over_wide_range_gets_clamped():
    raw = json.dumps({
        "intent": "trades_in_range", "ticker": None,
        "start_date": "2020-01-01", "end_date": "2026-07-31", "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["range_clamped"] is True
    # start_date walked forward to end_date - QA_MAX_RANGE_DAYS
    assert result["start_date"] > "2020-01-01"
    assert result["end_date"] == "2026-07-31"


# ─── trades_in_range ─────────────────────────────────────────────────────────

def _trades_df(rows):
    return pd.DataFrame(rows)


def test_trades_in_range_empty_df_returns_empty_list():
    assert trades_in_range(pd.DataFrame(), "2026-07-01", "2026-07-31") == []


def test_trades_in_range_none_df_returns_empty_list():
    assert trades_in_range(None, "2026-07-01", "2026-07-31") == []


def test_trades_in_range_sell_uses_stored_realized_pnl():
    df = _trades_df([{
        "ticker": "AAPL", "action": "SELL", "shares": 10, "price": 220.0,
        "realized_pnl": 150.0, "traded_at": "2026-07-15T10:00:00Z",
    }])
    result = trades_in_range(df, "2026-07-01", "2026-07-31")
    assert len(result) == 1
    assert result[0]["pnl"] == 150.0
    assert result[0]["pnl_label"] == "realized"


def test_trades_in_range_buy_still_held_computes_unrealized():
    df = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
        "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z",
    }])
    result = trades_in_range(df, "2026-07-01", "2026-07-31", current_prices={"AAPL": 220.0})
    assert result[0]["pnl"] == pytest.approx(200.0)  # (220-200)*10
    assert result[0]["pnl_label"] == "unrealized"


def test_trades_in_range_buy_position_closed_when_no_current_price():
    df = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
        "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z",
    }])
    result = trades_in_range(df, "2026-07-01", "2026-07-31", current_prices={})
    assert result[0]["pnl"] is None
    assert result[0]["pnl_label"] == "position_closed"


def test_trades_in_range_excludes_split_rows():
    df = _trades_df([
        {"ticker": "AAPL", "action": "SPLIT", "shares": 20, "price": 0,
         "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z"},
        {"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
         "realized_pnl": None, "traded_at": "2026-07-16T10:00:00Z"},
    ])
    result = trades_in_range(df, "2026-07-01", "2026-07-31")
    assert len(result) == 1
    assert result[0]["action"] == "BUY"


def test_trades_in_range_filters_outside_date_range():
    df = _trades_df([
        {"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
         "realized_pnl": None, "traded_at": "2026-06-01T10:00:00Z"},
        {"ticker": "AAPL", "action": "BUY", "shares": 5, "price": 210.0,
         "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z"},
    ])
    result = trades_in_range(df, "2026-07-01", "2026-07-31")
    assert len(result) == 1
    assert result[0]["shares"] == 5


def test_trades_in_range_end_date_is_inclusive():
    df = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
        "realized_pnl": None, "traded_at": "2026-07-31T23:00:00Z",
    }])
    result = trades_in_range(df, "2026-07-01", "2026-07-31")
    assert len(result) == 1


# ─── trades_for_ticker ───────────────────────────────────────────────────────

def test_trades_for_ticker_empty_df_returns_empty_list():
    assert trades_for_ticker(pd.DataFrame(), "AAPL") == []


def test_trades_for_ticker_none_df_returns_empty_list():
    assert trades_for_ticker(None, "AAPL") == []


def test_trades_for_ticker_no_ticker_returns_empty_list():
    df = _trades_df([{"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
                       "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z"}])
    assert trades_for_ticker(df, "") == []


def test_trades_for_ticker_filters_to_matching_ticker_only():
    df = _trades_df([
        {"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
         "realized_pnl": None, "traded_at": "2026-06-01T10:00:00Z"},
        {"ticker": "CRWD", "action": "BUY", "shares": 5, "price": 300.0,
         "realized_pnl": None, "traded_at": "2026-07-01T10:00:00Z"},
    ])
    result = trades_for_ticker(df, "crwd")
    assert len(result) == 1
    assert result[0]["ticker"] == "CRWD"


def test_trades_for_ticker_no_date_filter_spans_all_history():
    df = _trades_df([
        {"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
         "realized_pnl": None, "traded_at": "2020-01-01T10:00:00Z"},
        {"ticker": "AAPL", "action": "SELL", "shares": 10, "price": 250.0,
         "realized_pnl": 500.0, "traded_at": "2026-07-01T10:00:00Z"},
    ])
    result = trades_for_ticker(df, "AAPL")
    assert len(result) == 2
    assert result[0]["traded_at"] == "2020-01-01"  # oldest first
    assert result[1]["pnl"] == 500.0


def test_trades_for_ticker_mixed_date_formats_no_row_becomes_nat():
    # Regression test for a live production bug (2026-08-02): a broker
    # text-import row's traded_at is a bare date ("2026-07-07", no time/
    # offset) saved alongside rows with full ISO timestamps+offsets. Without
    # format="ISO8601", pd.to_datetime infers a single format from the FIRST
    # row and silently coerces every row that doesn't match to NaT via
    # errors="coerce" — which then rendered as the literal string "NaT" in
    # the Ask tab's trade table.
    df = _trades_df([
        {"ticker": "CRWD", "action": "BUY", "shares": 5, "price": 195.0,
         "realized_pnl": None, "traded_at": "2026-07-07"},  # bare date, RH text import
        {"ticker": "CRWD", "action": "BUY", "shares": 5, "price": 184.0,
         "realized_pnl": None, "traded_at": "2026-07-14T14:22:00+00:00"},
        {"ticker": "CRWD", "action": "SELL", "shares": 5, "price": 209.0,
         "realized_pnl": 97.5, "traded_at": "2026-07-14T18:56:00+00:00"},
    ])
    result = trades_for_ticker(df, "CRWD")
    assert len(result) == 3
    dates = [r["traded_at"] for r in result]
    assert "NaT" not in dates
    # Oldest first, correctly parsed. R2-A A6: a bare date is midnight UTC = the evening of the
    # day before in ET, so the ET date shown is 07-06 (the app's trades loader re-anchors
    # import rows to a real ET time before they reach this code; this test pins the raw read).
    assert dates[0] == "2026-07-06"


def test_trades_for_ticker_excludes_split_rows():
    df = _trades_df([
        {"ticker": "AAPL", "action": "SPLIT", "shares": 20, "price": 0,
         "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z"},
        {"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
         "realized_pnl": None, "traded_at": "2026-07-16T10:00:00Z"},
    ])
    result = trades_for_ticker(df, "AAPL")
    assert len(result) == 1
    assert result[0]["action"] == "BUY"


# ─── closed-lot detection (live production bug, 2026-08-02) ─────────────────
# A ticker fully sold and later re-bought had EVERY historical BUY row marked
# "unrealized" against today's price (the check was "is the ticker held
# ANYWHERE right now", not "is THIS lot still open") — silently duplicating
# P&L already reported on the matching SELL row(s). Confirmed live: an AAPL
# history with two closed round trips + one fresh re-buy showed three
# "unrealized" BUY rows instead of one. Fixed via investor_mirror.
# build_closed_lots() run over the FULL trade history.

def test_trades_for_ticker_fully_closed_lot_not_marked_unrealized_after_rebuy():
    df = _trades_df([
        {"id": 1, "ticker": "AAPL", "action": "BUY", "shares": 5, "price": 250.0,
         "realized_pnl": None, "traded_at": "2026-05-27T10:00:00Z"},
        {"id": 2, "ticker": "AAPL", "action": "SELL", "shares": 5, "price": 312.0,
         "realized_pnl": 310.0, "traded_at": "2026-05-29T10:00:00Z"},
        {"id": 3, "ticker": "AAPL", "action": "BUY", "shares": 5, "price": 305.0,
         "realized_pnl": None, "traded_at": "2026-07-31T10:00:00Z"},
    ])
    result = trades_for_ticker(df, "AAPL", current_prices={"AAPL": 308.91})
    by_date = {r["traded_at"]: r for r in result}
    # the closed 05-27 lot must NOT be marked unrealized just because AAPL
    # is held again via the later 07-31 re-buy
    assert by_date["2026-05-27"]["pnl_label"] == "position_closed"
    assert by_date["2026-05-27"]["pnl"] is None
    # the genuinely open 07-31 lot still marks correctly
    assert by_date["2026-07-31"]["pnl_label"] == "unrealized"
    assert by_date["2026-07-31"]["pnl"] == pytest.approx(19.55, abs=0.01)


def test_trades_for_ticker_partially_closed_lot_still_marks_unrealized():
    # A partial sale is a documented approximation (the UI caveats it), not
    # the bug being fixed here — only a FULLY closed lot should flip to
    # position_closed.
    df = _trades_df([
        {"id": 1, "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
         "realized_pnl": None, "traded_at": "2026-06-01T10:00:00Z"},
        {"id": 2, "ticker": "AAPL", "action": "SELL", "shares": 4, "price": 220.0,
         "realized_pnl": 80.0, "traded_at": "2026-06-15T10:00:00Z"},
    ])
    result = trades_for_ticker(df, "AAPL", current_prices={"AAPL": 230.0})
    buy_row = next(r for r in result if r["action"] == "BUY")
    assert buy_row["pnl_label"] == "unrealized"


def test_trades_in_range_closed_lot_detected_even_when_closing_sell_outside_range():
    # The BUY is inside the queried range; the SELL that fully closes it
    # happens AFTER the range end. Closed-lot detection must still see it —
    # it's computed from the full trades_df, not the range-filtered subset.
    df = _trades_df([
        {"id": 1, "ticker": "AAPL", "action": "BUY", "shares": 5, "price": 250.0,
         "realized_pnl": None, "traded_at": "2026-05-27T10:00:00Z"},
        {"id": 2, "ticker": "AAPL", "action": "SELL", "shares": 5, "price": 312.0,
         "realized_pnl": 310.0, "traded_at": "2026-09-01T10:00:00Z"},
    ])
    result = trades_in_range(df, "2026-05-01", "2026-05-31", current_prices={"AAPL": 320.0})
    assert len(result) == 1
    assert result[0]["pnl_label"] == "position_closed"


def test_closed_shares_by_buy_missing_id_column_does_not_crash():
    # Real trades_df from db.load_trades() always has an id column; test
    # fixtures elsewhere in this file often don't — must not crash either way.
    df = pd.DataFrame([
        {"ticker": "AAPL", "action": "BUY", "shares": 5, "price": 250.0,
         "realized_pnl": None, "traded_at": "2026-05-27T10:00:00Z"},
        {"ticker": "AAPL", "action": "SELL", "shares": 5, "price": 312.0,
         "realized_pnl": 310.0, "traded_at": "2026-05-29T10:00:00Z"},
    ])
    result = trades_for_ticker(df, "AAPL")
    assert result[0]["pnl_label"] == "position_closed"


# ─── reasoning surfacing (item 1, complete the circle) ──────────────────────
# _row_outcome (shared by trades_in_range/trades_for_ticker) now also reports
# whichever of a trade's own recorded user_thesis/notes/lesson fields are
# non-empty, joined into one short "reasoning" line — None when nothing was
# recorded, which is most trades.

def test_trades_in_range_reasoning_none_when_nothing_recorded():
    df = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
        "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z",
    }])
    result = trades_in_range(df, "2026-07-01", "2026-07-31")
    assert result[0]["reasoning"] is None


def test_trades_in_range_reasoning_surfaces_user_thesis():
    df = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
        "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z",
        "user_thesis": "Breaking out above 200-day MA on strong volume.",
    }])
    result = trades_in_range(df, "2026-07-01", "2026-07-31")
    assert "Breaking out above 200-day MA" in result[0]["reasoning"]


def test_trades_for_ticker_reasoning_combines_thesis_notes_lesson():
    df = _trades_df([{
        "ticker": "CRWD", "action": "SELL", "shares": 5, "price": 209.0,
        "realized_pnl": 97.5, "traded_at": "2026-07-14T18:56:00+00:00",
        "user_thesis": "entry thesis", "notes": "sold on earnings pop",
        "lesson": "should have held longer",
    }])
    result = trades_for_ticker(df, "CRWD")
    reasoning = result[0]["reasoning"]
    assert "thesis: entry thesis" in reasoning
    assert "note: sold on earnings pop" in reasoning
    assert "lesson: should have held longer" in reasoning


def test_trades_for_ticker_reasoning_ignores_blank_fields():
    df = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
        "realized_pnl": None, "traded_at": "2026-07-15T10:00:00Z",
        "user_thesis": "   ", "notes": None, "lesson": "",
    }])
    result = trades_for_ticker(df, "AAPL")
    assert result[0]["reasoning"] is None


def test_facts_to_text_trade_lookup_includes_reasoning_inline():
    facts = [{"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
              "traded_at": "2026-07-15", "pnl": None, "pnl_label": "unknown",
              "reasoning": "thesis: breaking out"}]
    text = facts_to_text("trade_lookup", facts)
    assert "thesis: breaking out" in text


def test_facts_to_text_trade_lookup_no_reasoning_line_when_none():
    facts = [{"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
              "traded_at": "2026-07-15", "pnl": None, "pnl_label": "unknown",
              "reasoning": None}]
    text = facts_to_text("trade_lookup", facts)
    assert text.count(" — ") == 1  # only the P&L-label separator, no reasoning suffix


# ─── format_trades_table — business-language display, not raw dict keys ────

def test_format_trades_table_empty_list_returns_empty_df():
    result = format_trades_table([])
    assert result.empty


def test_format_trades_table_renames_columns_to_business_language():
    facts = [{"ticker": "HOOD", "action": "SELL", "shares": 10, "price": 95.77,
              "traded_at": "2026-07-24", "pnl": -181.15, "pnl_label": "realized"}]
    result = format_trades_table(facts)
    assert list(result.columns) == ["Ticker", "Action", "Shares", "Price ($)",
                                     "Date", "Gain/Loss ($)", "Status"]
    # no raw dev-facing keys survive in the displayed columns
    assert "pnl" not in result.columns
    assert "pnl_label" not in result.columns
    assert "traded_at" not in result.columns


def test_format_trades_table_renames_reasoning_to_notes():
    facts = [{"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
              "traded_at": "2026-07-15", "pnl": None, "pnl_label": "unknown",
              "reasoning": "thesis: breaking out"}]
    result = format_trades_table(facts)
    assert "Notes" in result.columns
    assert "reasoning" not in result.columns
    assert result["Notes"].iloc[0] == "thesis: breaking out"


def test_format_trades_table_reasoning_none_displays_as_dash():
    facts = [{"ticker": "AAPL", "action": "BUY", "shares": 10, "price": 200.0,
              "traded_at": "2026-07-15", "pnl": None, "pnl_label": "unknown",
              "reasoning": None}]
    result = format_trades_table(facts)
    assert result["Notes"].iloc[0] == "—"


def test_format_trades_table_relabels_status_values():
    facts = [
        {"ticker": "HOOD", "action": "SELL", "shares": 10, "price": 95.77,
         "traded_at": "2026-07-24", "pnl": -181.15, "pnl_label": "realized"},
        {"ticker": "HOOD", "action": "BUY", "shares": 5, "price": 117.77,
         "traded_at": "2026-07-05", "pnl": None, "pnl_label": "position_closed"},
    ]
    result = format_trades_table(facts)
    statuses = list(result["Status"])
    assert "Realized" in statuses
    assert "Position closed (see matching sale)" in statuses
    # the raw enum strings themselves must not leak through
    assert "realized" not in statuses
    assert "position_closed" not in statuses


# ─── recommendation_outcome ──────────────────────────────────────────────────

def _recs_df(rows):
    return pd.DataFrame(rows)


def test_recommendation_outcome_no_match_returns_found_false():
    recs = _recs_df([{"ticker": "MSFT", "rec_date": "2026-07-20", "rec_type": "new_pick"}])
    result = recommendation_outcome("AAPL", "2026-07-20", recs)
    assert result["found"] is False
    assert "no recommendation on record" in result["reason"]


def test_recommendation_outcome_empty_recs_df_returns_found_false():
    result = recommendation_outcome("AAPL", "2026-07-20", pd.DataFrame())
    assert result["found"] is False


def test_recommendation_outcome_match_returns_pillar_scores():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "conviction": "high", "thesis": "uptrend",
        "t_score": 80, "bq_score": 70, "val_score": 58,
        "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("aapl", "2026-07-20", recs)
    assert result["found"] is True
    assert result["composite_score"] == 75
    assert result["t_score"] == 80
    assert result["val_score"] == 58


def test_recommendation_outcome_null_pillars_in_mixed_frame_narrate_not_nan():
    # In a frame where ANOTHER row has values, a NULL cell comes back from
    # to_dict() as float NaN, not None -- it must still read as "not recorded".
    recs = _recs_df([
        {"ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
         "composite_score": 75, "conviction": "high", "thesis": None,
         "t_score": None, "bq_score": None, "val_score": None,
         "price_at_surface": None},
        {"ticker": "MSFT", "rec_date": "2026-07-20", "rec_type": "new_pick",
         "composite_score": 70, "conviction": "high", "thesis": "x",
         "t_score": 80, "bq_score": 70, "val_score": 58,
         "price_at_surface": 300.0},
    ])
    result = recommendation_outcome("AAPL", "2026-07-20", recs)
    assert result["t_score"] is None and result["bq_score"] is None
    assert result["val_score"] is None and result["price_at_surface"] is None
    text = facts_to_text("rec_outcome", result)
    assert "nan" not in text.lower()
    assert text.count("not recorded (not captured for this recommendation, or not measurable at the time)") == 3

def test_rec_outcome_narration_missing_composite_and_conviction_read_not_recorded():
    # A NULL composite / blank conviction must not narrate as "None" or an empty
    # value; a real composite of 0 must still print as 0.
    from stock_analyzer.portfolio_qa import facts_to_text
    base = {"found": True, "ticker": "AAA",
            "rec_date": "2026-10-01", "rec_type": "new_pick", "thesis": None}
    text = facts_to_text("rec_outcome", {**base, "composite_score": None, "conviction": ""})
    assert "Composite score at surfacing: not recorded" in text
    assert "Conviction: not recorded" in text
    zero = facts_to_text("rec_outcome", {**base, "composite_score": 0, "conviction": "high"})
    assert "Composite score at surfacing: 0" in zero
    assert "Conviction: high" in zero


def test_recommendation_outcome_pre_pillar_persistence_row_has_none_pillars():
    # Simulates a row saved before the 2026-08-01 pillar-persistence change —
    # columns are simply absent from the loaded frame.
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "conviction": "high", "thesis": "uptrend",
        "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs)
    assert result["found"] is True
    assert result["t_score"] is None
    assert result["bq_score"] is None
    assert result["val_score"] is None


def test_recommendation_outcome_computes_price_move_when_history_given():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    dates = pd.date_range("2026-07-20", periods=10, freq="D")
    hist = pd.DataFrame({"Close": [200, 198, 195, 190, 185, 180, 178, 176, 174, 172]}, index=dates)
    result = recommendation_outcome("AAPL", "2026-07-20", recs, price_history_df=hist, horizon_days=5)
    assert result["price_at_horizon"] == 180.0
    assert result["pct_move"] == pytest.approx(-10.0)


def test_recommendation_outcome_currently_held_true_with_shares():
    # Regression, confirmed live 2026-09-05: currently_held is a SEPARATE
    # fact from acted_on — a position can be held today even when no BUY
    # fell inside the Pre-Mortem match window for THIS recommendation.
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, port_df=_port_df())
    assert result["currently_held"] is True
    assert result["current_shares"] == 10.0


def test_recommendation_outcome_currently_held_false_when_not_in_port_df():
    recs = _recs_df([{
        "ticker": "TSLA", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("TSLA", "2026-07-20", recs, port_df=_port_df())
    assert result["currently_held"] is False
    assert result["current_shares"] is None


def test_recommendation_outcome_currently_held_none_when_port_df_not_supplied():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs)
    assert result["currently_held"] is None
    assert result["current_shares"] is None


def test_facts_to_text_rec_outcome_mentions_currently_held():
    text = facts_to_text("rec_outcome", _rec_outcome_facts(currently_held=True, current_shares=1.0))
    assert "Currently held: 1 share(s) of AAPL." in text


def test_facts_to_text_rec_outcome_silent_when_not_currently_held():
    text = facts_to_text("rec_outcome", _rec_outcome_facts(currently_held=False, current_shares=None))
    assert "Currently held" not in text


# ─── _nearest_analyst_coverage / rec_outcome analyst cross-reference (Tier 2) ─

def _coverage_df(rows):
    return pd.DataFrame(rows)


def test_nearest_analyst_coverage_finds_closest_row_within_window():
    coverage = _coverage_df([
        {"ticker": "AAPL", "article_date": "2026-07-15", "consensus_rating": "Buy", "avg_pt": 220.0, "report_type": "reiteration"},
        {"ticker": "AAPL", "article_date": "2026-07-18", "consensus_rating": "Strong Buy", "avg_pt": 230.0, "report_type": "upgrade"},
    ])
    result = _nearest_analyst_coverage(coverage, "aapl", "2026-07-20", window_days=30)
    assert result is not None
    assert result["article_date"] == "2026-07-18"  # closer to 07-20 than 07-15
    assert result["days_from_rec"] == -2
    assert result["consensus_rating"] == "Strong Buy"
    assert result["avg_pt"] == 230.0


def test_nearest_analyst_coverage_prefers_closer_row_after_rec_date():
    coverage = _coverage_df([
        {"ticker": "AAPL", "article_date": "2026-07-01", "consensus_rating": "Hold", "avg_pt": 200.0, "report_type": "reiteration"},
        {"ticker": "AAPL", "article_date": "2026-07-22", "consensus_rating": "Buy", "avg_pt": 215.0, "report_type": "pt_change"},
    ])
    result = _nearest_analyst_coverage(coverage, "AAPL", "2026-07-20", window_days=30)
    assert result["article_date"] == "2026-07-22"
    assert result["days_from_rec"] == 2


def test_nearest_analyst_coverage_outside_window_returns_none():
    coverage = _coverage_df([
        {"ticker": "AAPL", "article_date": "2026-04-01", "consensus_rating": "Buy", "avg_pt": 200.0, "report_type": "initiation"},
    ])
    result = _nearest_analyst_coverage(coverage, "AAPL", "2026-07-20", window_days=30)
    assert result is None


def test_nearest_analyst_coverage_different_ticker_returns_none():
    coverage = _coverage_df([
        {"ticker": "MSFT", "article_date": "2026-07-18", "consensus_rating": "Buy", "avg_pt": 400.0, "report_type": "reiteration"},
    ])
    result = _nearest_analyst_coverage(coverage, "AAPL", "2026-07-20", window_days=30)
    assert result is None


def test_nearest_analyst_coverage_empty_or_none_df_returns_none():
    assert _nearest_analyst_coverage(pd.DataFrame(), "AAPL", "2026-07-20", window_days=30) is None
    assert _nearest_analyst_coverage(None, "AAPL", "2026-07-20", window_days=30) is None


def test_recommendation_outcome_analyst_checked_true_with_match():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    coverage = _coverage_df([
        {"ticker": "AAPL", "article_date": "2026-07-18", "consensus_rating": "Strong Buy", "avg_pt": 230.0, "report_type": "upgrade"},
    ])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, coverage_df=coverage)
    assert result["analyst_checked"] is True
    assert result["analyst_article_date"] == "2026-07-18"
    assert result["analyst_days_from_rec"] == -2
    assert result["analyst_consensus"] == "Strong Buy"
    assert result["analyst_avg_pt"] == 230.0


def test_recommendation_outcome_analyst_checked_false_when_no_match_in_window():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    coverage = _coverage_df([
        {"ticker": "AAPL", "article_date": "2026-01-01", "consensus_rating": "Hold", "avg_pt": 190.0, "report_type": "reiteration"},
    ])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, coverage_df=coverage)
    assert result["analyst_checked"] is False
    assert result["analyst_article_date"] is None


def test_recommendation_outcome_analyst_checked_none_when_coverage_df_not_supplied():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs)
    assert result["analyst_checked"] is None


def test_facts_to_text_rec_outcome_mentions_analyst_coverage():
    text = facts_to_text("rec_outcome", _rec_outcome_facts(
        analyst_checked=True, analyst_article_date="2026-07-18",
        analyst_days_from_rec=-2, analyst_consensus="Strong Buy", analyst_avg_pt=230.0,
    ))
    assert "2026-07-18" in text
    assert "2 day(s) before the recommendation" in text
    assert "Strong Buy" in text
    assert "$230.00" in text


def test_facts_to_text_rec_outcome_silent_when_analyst_not_checked_or_not_found():
    text_not_checked = facts_to_text("rec_outcome", _rec_outcome_facts(analyst_checked=None))
    assert "analyst coverage" not in text_not_checked.lower()
    text_checked_false = facts_to_text("rec_outcome", _rec_outcome_facts(analyst_checked=False))
    assert "analyst coverage" not in text_checked_false.lower()


def test_facts_to_text_rec_outcome_analyst_nan_pt_omits_price_target_clause():
    # Regression (Opus review finding, 2026-09-07): analyst_avg_pt is a raw
    # DataFrame cell (float64 column) -- a genuinely unrecorded PT can
    # arrive as numpy NaN rather than Python None, and NaN passes a bare
    # "is not None" check, which would have rendered the nonsensical
    # "average price target $0.00" instead of omitting the clause entirely.
    text = facts_to_text("rec_outcome", _rec_outcome_facts(
        analyst_checked=True, analyst_article_date="2026-07-18",
        analyst_days_from_rec=-2, analyst_consensus="Hold", analyst_avg_pt=float("nan"),
    ))
    assert "price target" not in text
    assert "$0.00" not in text
    assert "Hold" in text


def test_recommendation_outcome_computes_price_move_with_tz_aware_history():
    # Regression: fetch_price_history returns a tz-aware (America/New_York)
    # index in production (confirmed live 2026-09-05 against MU) — comparing
    # it directly against the tz-naive rd_ts raised a TypeError, silently
    # caught by the function's own except-return-result, so every
    # rec_outcome query always reported "not enough forward history"
    # regardless of real data availability. This must compute a real move,
    # not silently degrade to None.
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    dates = pd.date_range("2026-07-20", periods=10, freq="D", tz="America/New_York")
    hist = pd.DataFrame({"Close": [200, 198, 195, 190, 185, 180, 178, 176, 174, 172]}, index=dates)
    result = recommendation_outcome("AAPL", "2026-07-20", recs, price_history_df=hist, horizon_days=5)
    assert result["price_at_horizon"] == 180.0
    assert result["pct_move"] == pytest.approx(-10.0)


def test_recommendation_outcome_not_enough_forward_history_leaves_move_none():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    dates = pd.date_range("2026-07-20", periods=3, freq="D")
    hist = pd.DataFrame({"Close": [200, 198, 195]}, index=dates)
    result = recommendation_outcome("AAPL", "2026-07-20", recs, price_history_df=hist, horizon_days=5)
    assert result["found"] is True
    assert result["price_at_horizon"] is None
    assert result["pct_move"] is None


# ─── recommendation_outcome — Pre-Mortem cross-reference (item 3, complete
# the circle) ─────────────────────────────────────────────────────────────
# Retrospective-only: narrate what the recorded Pre-Mortem case-against/exit
# commitment said, and what actually happened — never a new recommendation.

def test_recommendation_outcome_without_trades_df_leaves_premortem_none():
    # trades_df omitted entirely (default) -> "not checked", distinct from
    # "checked, nothing found" (acted_on False).
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs)
    assert result["acted_on"] is None
    assert result["premortem_case_against"] is None
    assert result["premortem_commitment"] is None


def test_recommendation_outcome_no_matching_buy_sets_acted_on_false():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    trades = _trades_df([{
        "ticker": "AAPL", "action": "SELL", "shares": 5, "price": 210.0,
        "realized_pnl": 50.0, "traded_at": "2025-01-01T10:00:00Z",  # not a BUY, and far outside window
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, trades_df=trades)
    assert result["acted_on"] is False
    assert result["premortem_case_against"] is None


def test_recommendation_outcome_finds_buy_and_surfaces_premortem():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    trades = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 201.0,
        "realized_pnl": None, "traded_at": "2026-07-21T10:00:00Z",
        "user_thesis": "breakout above resistance", "notes": None, "lesson": None,
        "premortem_case_against": [
            {"angle": "macro", "argument": "rate-cut delay could hit growth names"},
        ],
        "premortem_commitment": "exit if it closes below $190",
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, trades_df=trades)
    assert result["acted_on"] is True
    assert result["user_thesis"] == "breakout above resistance"
    assert result["premortem_case_against"] == [
        {"angle": "macro", "argument": "rate-cut delay could hit growth names"}
    ]
    assert result["premortem_commitment"] == "exit if it closes below $190"


def test_recommendation_outcome_buy_outside_window_not_matched():
    from stock_analyzer.constants import QA_PREMORTEM_TRADE_MATCH_WINDOW_DAYS
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    late = pd.Timestamp("2026-07-20") + pd.Timedelta(days=QA_PREMORTEM_TRADE_MATCH_WINDOW_DAYS + 5)
    trades = _trades_df([{
        "ticker": "AAPL", "action": "BUY", "shares": 10, "price": 205.0,
        "realized_pnl": None, "traded_at": late.isoformat() + "Z",
        "premortem_case_against": None, "premortem_commitment": None,
    }])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, trades_df=trades)
    assert result["acted_on"] is False


def test_recommendation_outcome_multiple_buys_picks_earliest_in_window():
    recs = _recs_df([{
        "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "price_at_surface": 200.0,
    }])
    trades = _trades_df([
        {"ticker": "AAPL", "action": "BUY", "shares": 5, "price": 202.0,
         "realized_pnl": None, "traded_at": "2026-07-22T10:00:00Z",
         "premortem_commitment": "second buy commitment"},
        {"ticker": "AAPL", "action": "BUY", "shares": 5, "price": 201.0,
         "realized_pnl": None, "traded_at": "2026-07-21T10:00:00Z",
         "premortem_commitment": "first buy commitment"},
    ])
    result = recommendation_outcome("AAPL", "2026-07-20", recs, trades_df=trades)
    assert result["premortem_commitment"] == "first buy commitment"


# ─── facts_to_text — the "never invent a value" discipline ──────────────────

def test_facts_to_text_rec_outcome_states_missing_pillars_plainly():
    facts = {
        "found": True, "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "conviction": "high", "thesis": None,
        "t_score": None, "bq_score": None, "val_score": None,
        "price_at_surface": 200.0, "horizon_days": 5,
        "price_at_horizon": None, "pct_move": None,
    }
    text = facts_to_text("rec_outcome", facts)
    assert "not recorded (not captured for this recommendation, or not measurable at the time)" in text


def test_facts_to_text_rec_outcome_formats_prices_with_two_decimals():
    # Same formatting bug class as holding_lookup/portfolio_summary/
    # sector_composition — a whole-dollar price_at_surface/price_at_horizon
    # must render as "$200.00"/"$210.00", not "$200.0"/"$210.0".
    facts = {
        "found": True, "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "conviction": "high", "thesis": None,
        "t_score": None, "bq_score": None, "val_score": None,
        "price_at_surface": 200.0, "horizon_days": 5,
        "price_at_horizon": 210.0, "pct_move": 5.0,
    }
    text = facts_to_text("rec_outcome", facts)
    assert "$200.00" in text
    assert "$210.00" in text


def test_facts_to_text_rec_outcome_not_found_states_reason():
    text = facts_to_text("rec_outcome", {"found": False, "reason": "no recommendation on record for that ticker/date"})
    assert "no recommendation on record" in text


def test_facts_to_text_rec_outcome_price_at_horizon_without_pct_move_does_not_crash():
    # Regression, confirmed live 2026-09-05 (MU): price_at_horizon can be
    # computed while price_at_surface/pct_move stay None (an older
    # recommendation row with no price_at_surface on record) — the two
    # don't always travel together. An f-string ":+.1f" spec applied
    # directly to a None pct_move used to raise "unsupported format
    # string passed to NoneType.__format__", crashing the whole answer.
    facts = {
        "found": True, "ticker": "MU", "rec_date": "2026-06-26", "rec_type": "buy_candidate",
        "composite_score": 66.3, "conviction": "medium", "thesis": None,
        "t_score": None, "bq_score": None, "val_score": None,
        "price_at_surface": None, "horizon_days": 5,
        "price_at_horizon": 984.75, "pct_move": None,
        "acted_on": False, "trade_notes": None, "trade_lesson": None,
        "user_thesis": None, "premortem_case_against": None, "premortem_commitment": None,
    }
    text = facts_to_text("rec_outcome", facts)  # must not raise
    assert "984.75" in text
    assert "not recorded" in text
    assert "percent move not available" in text


def _rec_outcome_facts(**overrides):
    base = {
        "found": True, "ticker": "AAPL", "rec_date": "2026-07-20", "rec_type": "new_pick",
        "composite_score": 75, "conviction": "high", "thesis": None,
        "t_score": None, "bq_score": None, "val_score": None,
        "price_at_surface": 200.0, "horizon_days": 5,
        "price_at_horizon": None, "pct_move": None,
        "acted_on": None, "trade_notes": None, "trade_lesson": None,
        "user_thesis": None, "premortem_case_against": None, "premortem_commitment": None,
    }
    base.update(overrides)
    return base


def test_facts_to_text_rec_outcome_not_acted_on_states_it_plainly():
    text = facts_to_text("rec_outcome", _rec_outcome_facts(acted_on=False))
    assert "doesn't look like it was acted on" in text


def test_facts_to_text_rec_outcome_not_checked_says_nothing_extra():
    # acted_on is None (trades_df wasn't supplied) -> no acted-on line at all,
    # not a false claim either way.
    text = facts_to_text("rec_outcome", _rec_outcome_facts(acted_on=None))
    assert "acted on" not in text


def test_facts_to_text_rec_outcome_includes_premortem_case_against():
    text = facts_to_text("rec_outcome", _rec_outcome_facts(
        acted_on=True,
        premortem_case_against=[{"angle": "macro", "argument": "rate-cut delay could hit growth names"}],
    ))
    assert "Pre-Mortem risk case (macro): rate-cut delay could hit growth names" in text


def test_facts_to_text_rec_outcome_includes_exit_commitment():
    text = facts_to_text("rec_outcome", _rec_outcome_facts(
        acted_on=True, premortem_commitment="exit if it closes below $190",
    ))
    assert "exit if it closes below $190" in text


def test_facts_to_text_trades_in_range_empty_says_no_trades():
    text = facts_to_text("trades_in_range", [])
    assert "No trades" in text


def test_facts_to_text_trade_lookup_empty_says_no_trades_on_record():
    text = facts_to_text("trade_lookup", [])
    assert "No trades on record" in text


def test_facts_to_text_trade_lookup_renders_trade_list():
    facts = [{"ticker": "CRWD", "action": "BUY", "shares": 5, "price": 300.0,
              "traded_at": "2026-07-01", "pnl": 100.0, "pnl_label": "unrealized"}]
    text = facts_to_text("trade_lookup", facts)
    assert "CRWD" in text
    assert "100.00" in text


# ─── generate_* — fail-open contract ─────────────────────────────────────────

def test_parse_question_no_api_key_returns_none():
    assert parse_question("how many trades last week", "", "2026-08-01") is None


def test_parse_question_empty_question_returns_none():
    assert parse_question("", "fake-key", "2026-08-01") is None


def test_narrate_answer_no_api_key_returns_none():
    assert narrate_answer("trades_in_range", [], "") is None


# ─── LAST_*_ERROR diagnostics — mirrors analyst_intel.LAST_EXTRACT_ERROR ────

def test_parse_question_no_api_key_sets_last_parse_error():
    import stock_analyzer.portfolio_qa as qa_mod
    qa_mod.parse_question("how many trades last week", "", "2026-08-01")
    assert qa_mod.LAST_PARSE_ERROR is not None


def test_narrate_answer_no_api_key_sets_last_narrate_error():
    import stock_analyzer.portfolio_qa as qa_mod
    qa_mod.narrate_answer("trades_in_range", [], "")
    assert qa_mod.LAST_NARRATE_ERROR is not None


# ─── narrate_answer — dollar-sign escaping (live production bug, 2026-08-02) ─
#
# Streamlit's st.markdown renders a $...$ pair as inline LaTeX math. A real
# answer mentioning two (or more) dollar amounts — routine for this feature —
# had the prose BETWEEN the first and second "$" silently swallowed into a
# garbled math span in production. The fix escapes every literal "$" to "\$"
# before the text is returned to the caller (which renders it via
# st.markdown), independent of what the caller does.

def test_narrate_answer_escapes_dollar_signs_in_response():
    _install_fake_anthropic(
        "You bought 5 shares at $117.77 and sold at $95.77 for a loss."
    )
    answer = narrate_answer("trade_lookup", [], "fake-key")
    assert answer == (
        "You bought 5 shares at \\$117.77 and sold at \\$95.77 for a loss."
    )
    assert "95.77" in answer


def test_narrate_answer_single_dollar_sign_also_escaped():
    _install_fake_anthropic("The realized loss was $181.15.")
    answer = narrate_answer("trade_lookup", [], "fake-key")
    assert answer == "The realized loss was \\$181.15."


def test_narrate_answer_no_dollar_signs_unaffected():
    _install_fake_anthropic("No dollar amounts mentioned here at all.")
    answer = narrate_answer("trade_lookup", [], "fake-key")
    assert answer == "No dollar amounts mentioned here at all."


def test_narrate_answer_real_exception_sets_last_narrate_error_message():
    import stock_analyzer.portfolio_qa as qa_mod
    _install_fake_anthropic(raise_exc=RuntimeError("rate limit exceeded"))
    answer = qa_mod.narrate_answer("trade_lookup", [], "fake-key")
    assert answer is None
    assert "rate limit exceeded" in qa_mod.LAST_NARRATE_ERROR


def test_narrate_answer_empty_response_returns_none_with_reason():
    import stock_analyzer.portfolio_qa as qa_mod
    _install_fake_anthropic("")
    answer = qa_mod.narrate_answer("trade_lookup", [], "fake-key")
    assert answer is None
    # llm.parse_response treats empty text as no reply (P2-a1), so the reason
    # now comes from llm rather than narrate_answer's own empty-text branch.
    assert qa_mod.LAST_NARRATE_ERROR.startswith("no text in reply (empty text")


# ─── parse_question — real success path via the fake client ────────────────

def test_parse_question_real_success_path_via_fake_client():
    _install_fake_anthropic(json.dumps({
        "intent": "trade_lookup", "ticker": "HOOD",
        "start_date": None, "end_date": None, "horizon_days": None,
    }))
    result = parse_question("how much did I lose on HOOD trade?", "fake-key", "2026-08-02")
    assert result is not None
    assert result["intent"] == "trade_lookup"
    assert result["ticker"] == "HOOD"


def test_parse_question_real_exception_sets_last_parse_error_message():
    import stock_analyzer.portfolio_qa as qa_mod
    _install_fake_anthropic(raise_exc=RuntimeError("connection reset"))
    result = qa_mod.parse_question("how much did I lose on HOOD trade?", "fake-key", "2026-08-02")
    assert result is None
    assert "connection reset" in qa_mod.LAST_PARSE_ERROR


# ─── parse_question — history passed through to the system prompt (item 2) ──

def test_parse_question_sends_history_in_system_prompt():
    captured = {}

    class _CapturingMessages:
        def create(self, **kwargs):
            captured.update(kwargs)
            return _FakeResponse(json.dumps({
                "intent": "trade_lookup", "ticker": "MSFT",
                "start_date": None, "end_date": None, "horizon_days": None,
            }))

    class _CapturingClient:
        def __init__(self, **kwargs):
            self.messages = _CapturingMessages()

    fake_mod = types.ModuleType("anthropic")
    fake_mod.Anthropic = lambda **kwargs: _CapturingClient()
    sys.modules["anthropic"] = fake_mod

    history = [{"question": "what was my trade on AAPL?", "answer": "You bought AAPL at $200."}]
    result = parse_question("what about MSFT instead?", "fake-key", "2026-08-02", history)
    assert result["ticker"] == "MSFT"
    assert "Conversation so far" in captured["system"]
    assert "what was my trade on AAPL?" in captured["system"]


def test_parse_question_no_history_matches_prior_behavior():
    _install_fake_anthropic(json.dumps({
        "intent": "trade_lookup", "ticker": "HOOD",
        "start_date": None, "end_date": None, "horizon_days": None,
    }))
    result = parse_question("how much did I lose on HOOD trade?", "fake-key", "2026-08-02")
    assert result["ticker"] == "HOOD"


# ─── new intents (holding_lookup / portfolio_summary / sector_composition) ──

def test_valid_intents_include_the_three_new_intents():
    assert "holding_lookup" in _VALID_INTENTS
    assert "portfolio_summary" in _VALID_INTENTS
    assert "sector_composition" in _VALID_INTENTS


def test_parse_parsed_query_holding_lookup_missing_ticker_becomes_unsupported():
    raw = json.dumps({
        "intent": "holding_lookup", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "unsupported"
    assert result["reason"] == _REASON_NO_TICKER


def test_parse_parsed_query_valid_holding_lookup():
    raw = json.dumps({
        "intent": "holding_lookup", "ticker": "dell",
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "holding_lookup"
    assert result["ticker"] == "DELL"


def test_parse_parsed_query_valid_portfolio_summary():
    raw = json.dumps({
        "intent": "portfolio_summary", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "portfolio_summary"


def test_parse_parsed_query_valid_sector_composition():
    raw = json.dumps({
        "intent": "sector_composition", "ticker": None,
        "start_date": None, "end_date": None, "horizon_days": None,
    })
    result = parse_parsed_query(raw)
    assert result["intent"] == "sector_composition"


def _port_df():
    return pd.DataFrame([
        {"Ticker": "AAPL", "Sector": "Technology", "Shares": 10.0, "Avg Cost": 150.0,
         "Market Value": 2000.0, "P&L ($)": 500.0, "P&L (%)": 33.3, "Score": 72,
         "Weight (%)": 40.0},
        {"Ticker": "DUK", "Sector": "Utilities", "Shares": 20.0, "Avg Cost": 90.0,
         "Market Value": 1800.0, "P&L ($)": 0.0, "P&L (%)": 0.0, "Score": 55,
         "Weight (%)": 36.0},
        {"Ticker": "HOOD", "Sector": "Financials", "Shares": 5.0, "Avg Cost": 100.0,
         "Market Value": 1200.0, "P&L ($)": -300.0, "P&L (%)": -20.0, "Score": 44,
         "Weight (%)": 24.0},
    ])


# ─── current_holding ─────────────────────────────────────────────────────────

def test_current_holding_found_populates_all_fields():
    result = current_holding(_port_df(), "aapl")
    assert result["found"] is True
    assert result["ticker"] == "AAPL"
    assert result["shares"] == 10.0
    assert result["avg_cost"] == 150.0
    assert result["current_price"] == pytest.approx(200.0)  # 2000/10
    assert result["market_value"] == 2000.0
    assert result["pnl_dollar"] == 500.0
    assert result["pnl_pct"] == 33.3
    assert result["weight_pct"] == 40.0
    assert result["composite_score"] == 72
    assert result["sector"] == "Technology"


def test_current_holding_not_held_ticker():
    result = current_holding(_port_df(), "MSFT")
    assert result["found"] is False
    assert result["reason"] == "not_held"


def test_current_holding_none_port_df():
    result = current_holding(None, "AAPL")
    assert result["found"] is False
    assert result["reason"] == "portfolio_not_loaded"


def test_current_holding_empty_port_df():
    result = current_holding(pd.DataFrame(), "AAPL")
    assert result["found"] is False
    assert result["reason"] == "portfolio_not_loaded"


# ─── portfolio_summary ───────────────────────────────────────────────────────

def test_portfolio_summary_computes_totals_and_best_worst():
    result = portfolio_summary(_port_df())
    assert result["found"] is True
    assert result["position_count"] == 3
    assert result["total_value"] == pytest.approx(5000.0)
    # total cost = 10*150 + 20*90 + 5*100 = 1500+1800+500 = 3800; pnl = 1200
    assert result["total_pnl_dollar"] == pytest.approx(1200.0)
    assert result["best_ticker"] == "AAPL"
    assert result["best_pnl_pct"] == 33.3
    assert result["worst_ticker"] == "HOOD"
    assert result["worst_pnl_pct"] == -20.0


def test_portfolio_summary_none_port_df():
    result = portfolio_summary(None)
    assert result["found"] is False
    assert result["reason"] == "portfolio_not_loaded"


def test_portfolio_summary_empty_port_df():
    result = portfolio_summary(pd.DataFrame())
    assert result["found"] is False
    assert result["reason"] == "portfolio_not_loaded"


# ─── sector_composition ──────────────────────────────────────────────────────

def test_sector_composition_multi_sector_sorted_descending():
    result = sector_composition(_port_df())
    assert [r["sector"] for r in result] == ["Technology", "Utilities", "Financials"]
    tech = result[0]
    assert tech["value"] == 2000.0
    assert tech["pct"] == pytest.approx(40.0, abs=0.1)


def test_sector_composition_none_port_df_returns_empty_list():
    assert sector_composition(None) == []


def test_sector_composition_empty_port_df_returns_empty_list():
    assert sector_composition(pd.DataFrame()) == []


# ─── facts_to_text — new intents ─────────────────────────────────────────────

def test_facts_to_text_holding_lookup_not_loaded():
    text = facts_to_text("holding_lookup", {"found": False, "reason": "portfolio_not_loaded"})
    assert "isn't loaded" in text


def test_facts_to_text_holding_lookup_not_held():
    text = facts_to_text("holding_lookup", {"found": False, "reason": "not_held"})
    assert "don't currently hold" in text


def test_facts_to_text_holding_lookup_found():
    facts = current_holding(_port_df(), "AAPL")
    text = facts_to_text("holding_lookup", facts)
    assert "AAPL" in text
    assert "Shares held: 10" in text


def test_facts_to_text_holding_lookup_formats_dollar_figures_with_two_decimals():
    # Regression, confirmed live 2026-09-07: whole-dollar figures (e.g. avg
    # cost $210.0) were interpolated bare, so the narrator faithfully echoed
    # "$210.0"/"$1152.0" instead of "$210.00"/"$1152.00" — a real formatting
    # bug, not a narrator hallucination (the narrator is instructed to write
    # a given figure exactly as given, which it did; the bug was upstream).
    facts = current_holding(_port_df(), "AAPL")  # Avg Cost 150.0, Market Value 2000.0
    text = facts_to_text("holding_lookup", facts)
    assert "$150.00" in text
    assert "$150.0 " not in text and not text.rstrip().endswith("$150.0")
    assert "$2000.00" in text
    assert "$200.00" in text  # current_price = 2000.0 / 10 shares


def test_facts_to_text_portfolio_summary_not_loaded():
    text = facts_to_text("portfolio_summary", {"found": False, "reason": "portfolio_not_loaded"})
    assert "isn't loaded" in text


def test_facts_to_text_portfolio_summary_found():
    facts = portfolio_summary(_port_df())
    text = facts_to_text("portfolio_summary", facts)
    assert "Number of positions: 3" in text
    assert "AAPL" in text
    assert "HOOD" in text


def test_facts_to_text_portfolio_summary_formats_total_value_with_two_decimals():
    facts = portfolio_summary(_port_df())  # total market value 5000.0
    text = facts_to_text("portfolio_summary", facts)
    assert "$5000.00" in text


def test_facts_to_text_sector_composition_empty_says_not_loaded():
    text = facts_to_text("sector_composition", [])
    assert "isn't loaded" in text or "no sector data" in text


def test_facts_to_text_sector_composition_found():
    facts = sector_composition(_port_df())
    text = facts_to_text("sector_composition", facts)
    assert "Technology" in text
    assert "Utilities" in text


def test_facts_to_text_sector_composition_formats_value_with_two_decimals():
    facts = sector_composition(_port_df())  # Technology sector value 2000.0
    text = facts_to_text("sector_composition", facts)
    assert "$2000.00" in text

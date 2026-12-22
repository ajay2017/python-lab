"""stock_analyzer/trade_caption.py -- the caption under the Analysis trade
buttons (S-D C4). Pure."""
import pytest

from stock_analyzer.trade_caption import context_caption

pytestmark = pytest.mark.fast


def _default(label, score):
    return f"Opens Trade Journal pre-filled with **{label} · {score}/100** as the signal context."


_SELL_ONLY = "Opens Trade Journal pre-filled with Act Today's sell call."


def _both(label, score):
    return (f"📒 Add opens Trade Journal pre-filled with **{label} · {score}/100**; "
            "📒 Sell per Act Today with Act Today's sell call.")


# Batch 1b C1b: a SELL button is only ever "📒 Sell per Act Today" (Act Today's own sell, logged
# as followed), so its pre-fill is Act Today's call on every label; the old "Selling goes against
# today's Buy call … you choose" wording (a second voice beside that call) is gone.
@pytest.mark.parametrize("label", ["Strong Buy", "Buy", "Hold", "Sell", "Strong Sell"])
def test_sell_only_button_is_act_todays_call_on_every_label(label):
    assert context_caption(label, 71.4, {"SELL"}) == _SELL_ONLY


def test_no_second_voice_wording_left():
    for label in ("Buy", "Strong Buy", "Hold"):
        for shown in ({"SELL"}, {"BUY", "SELL"}, {"BUY"}):
            t = context_caption(label, 71.0, shown)
            assert "goes against" not in t and "you choose" not in t


def test_buy_with_both_buttons_names_each_prefill():
    assert context_caption("Buy", 71.0, {"BUY", "SELL"}) == _both("Buy", "71")


def test_hold_with_both_buttons_names_each_prefill():
    assert context_caption("Hold", 55.0, {"SELL", "BUY"}) == _both("Hold", "55")


def test_buy_with_only_buy_button_is_default():
    assert context_caption("Buy", 71.0, {"BUY"}) == _default("Buy", "71")


def test_empty_shown_is_none():
    assert context_caption("Buy", 71.0, set()) is None


def test_non_numeric_score_does_not_raise():
    for bad in (None, float("nan"), "abc"):
        assert "—/100" in context_caption("Buy", bad, {"BUY"})
        assert "—/100" in context_caption("Buy", bad, {"BUY", "SELL"})

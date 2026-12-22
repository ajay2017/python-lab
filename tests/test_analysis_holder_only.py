"""📈 Analysis: holder-only wording/buttons are gated on the one normalized held
test (`_sa_holding`).  Display-only; app.py is not imported, so each gate is
pinned structurally against the Analysis page slice.
"""
import pathlib

import pytest

pytestmark = pytest.mark.fast

APP = (pathlib.Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


def _src():
    a = APP.index('elif page == "📈 Analysis":')
    return APP[a:APP.index('elif page == "📋 Watchlist":')]


def test_non_held_sell_gets_a_caption_not_a_sell_button():
    s = _src()
    i = s.index("elif _sa_is_sell and not _sa_holding:")
    j = s.index("elif _sa_is_sell:", i)
    blk = s[i:j]
    assert "nothing to sell" in blk and "_render_trade_button(" not in blk
    assert "_render_sell_per_act_today(" not in blk
    # the held Sell branch follows the gate and draws Act Today's sell button, never its own
    held = s[j:s.index("elif _sa_is_hold:", j)]
    assert "_render_sell_per_act_today(" in held and "_render_trade_button(" not in held
    assert 'label=f"📒 Sell {ticker}"' not in s


def test_sell_button_is_holder_only_and_the_not_held_hold_has_no_buy_button():
    # Batch 1b C1b: the held Hold "📒 Trim" is gone; a holder's sell button is Act Today's own
    # (`_render_sell_per_act_today`), drawn under `if _sa_holding:` on Hold. A name you don't
    # hold with a Hold verdict is "Not a buy" in the decision line, so its old MANUAL
    # "📒 Add {ticker}" buy button is replaced by a caption (golden rule: no buy beside "Not a buy").
    s = _src()
    hold = s[s.index("elif _sa_is_hold:", s.index("elif _sa_is_sell:\n                    # Sell verdict")):]
    hold = hold[:hold.index("with _ap_c2:")]
    assert "if _sa_holding:" in hold
    assert hold.index("if _sa_holding:") < hold.index("_render_sell_per_act_today(")
    assert 'label=f"📒 Trim {ticker}"' not in s
    assert 'label=f"📒 Add {ticker}"' not in s
    full = s[s.index("elif _sa_is_hold:", s.index("elif _sa_is_sell:\n                    # Sell verdict")):]
    full = full[:full.index("# Buy signal")]
    assert "is not a buy today " in full and '"(Hold verdict).")' in full
    assert 'suggested_action="BUY"' not in full


def test_downside_if_you_hold_block_is_holder_only():
    s = _src()
    i = s.index('st.markdown("#### Downside Risk — If You Hold")')
    guard = s[s.rindex("\n", 0, s.rindex("if targets", 0, i)) + 1:i]
    assert "if targets and _sa_holding:" in guard
    # Option B C2 (B3): the not-held ATR downside caption is gone (a bare price level
    # beside the decision); the held stop caption is the only Exit Plan stop line
    assert "ATR downside level" not in s


def test_consider_smaller_entry_only_on_a_sized_buy():
    s = _src()
    i = s.index('targets.get("above_consensus")')
    blk = s[i:s.index("earn = r[\"earnings\"]", i)]
    gate = "if not (_sa_is_sell or _sa_is_hold or _da_held_back):"
    assert gate in blk
    warn = blk[blk.index(gate):blk.index("else:")]
    assert "Consider smaller entry" in warn
    neutral = blk[blk.index("else:"):]
    assert "Consider smaller entry" not in neutral
    assert "above the analyst target (\\\\${at:.2f}" in neutral

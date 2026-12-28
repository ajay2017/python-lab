"""WatchlistLensBesideHold (bug register, owner screenshot 2026-12-28, OXY before the open).

`watchlist_mirror.card_text` returns the card's ``institutional_lens`` only for a buy. For every other
kind (before the open, held, not in today's scan, no size, no decision) it returns None, so 📋 Watchlist's
"Why this matters" expander can't say "Execute the plan" beside a card whose decision is not a buy.
"""
import pytest

from stock_analyzer import daily_budget as dbud
from stock_analyzer import watchlist_mirror as wm
from tests.test_watchlist_mirror_c4b import CARD, _NON_BUY_ROWS, _ps

LENS = ("The setup you planned for is here. Execute the plan. "
        "Adjust the stop as the position matures.")
CARD_L = dict(CARD, institutional_lens=LENS)


def test_a_buy_keeps_its_lens():
    t = wm.card_text(wm.card_view({"status": dbud.SIZED, "ps": _ps(24), "note": "n"}), CARD_L)
    assert t["institutional_lens"] == LENS


@pytest.mark.parametrize("row", _NON_BUY_ROWS, ids=lambda r: str((r or {}).get("status")))
def test_a_non_buy_drops_the_lens(row):
    v = wm.card_view(row)
    assert v["kind"] != wm.KIND_BUY
    assert wm.card_text(v, CARD_L)["institutional_lens"] is None


@pytest.mark.parametrize("lens", [None, "", 5, ["x"]])
def test_a_buy_with_no_usable_lens_returns_none(lens):
    t = wm.card_text(wm.card_view({"status": dbud.SIZED, "ps": _ps(2), "note": "n"}),
                     dict(CARD, institutional_lens=lens))
    assert t["institutional_lens"] is None


@pytest.mark.parametrize("junk", [None, "x", {}, {"institutional_lens": 5}])
def test_never_raises_and_always_carries_the_key(junk):
    for view in (None, {}, wm.card_view(None), wm.card_view({"status": dbud.SIZED, "ps": _ps(2)})):
        assert wm.card_text(view, junk)["institutional_lens"] is None


def test_a_non_buy_never_carries_the_lens_even_when_the_view_is_broken():
    # a view with no kind is not a buy: the lens is dropped, not passed through
    assert wm.card_text({"kind": None}, CARD_L)["institutional_lens"] is None


def test_the_exception_path_drops_the_lens():
    class _Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("x")

    t = wm.card_text(_Boom(kind=wm.KIND_BUY), _Boom(institutional_lens=LENS))
    assert t["institutional_lens"] is None

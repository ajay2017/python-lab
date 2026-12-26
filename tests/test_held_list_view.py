"""A7 C2f (GrowHeldListResiduals): the pure first-K / rest split behind every capped held block
on Grow Today. `split(items, cap) -> (shown, rest)`: the first ``cap`` items and the remainder;
a non-list comes back as ([], []); a negative cap is treated as 0; the input is never mutated.
"""
import pytest

from stock_analyzer import held_list_view

pytestmark = pytest.mark.fast


@pytest.mark.parametrize("bad", [None, "abc", 5, 1.5, {"a": 1}, ("a", "b"), {"x"}, object()])
def test_non_list_input_gives_two_empty_lists(bad):
    assert held_list_view.split(bad, 4) == ([], [])


def test_empty_list():
    assert held_list_view.split([], 4) == ([], [])


def test_list_shorter_than_cap_shows_all_and_no_rest():
    items = ["a", "b"]
    assert held_list_view.split(items, 4) == (["a", "b"], [])


def test_list_equal_to_cap_shows_all_and_no_rest():
    items = ["a", "b", "c", "d"]
    assert held_list_view.split(items, 4) == (["a", "b", "c", "d"], [])


def test_list_longer_than_cap_splits_in_order():
    items = ["a", "b", "c", "d", "e", "f"]
    shown, rest = held_list_view.split(items, 4)
    assert shown == ["a", "b", "c", "d"]
    assert rest == ["e", "f"]


def test_one_over_the_cap_puts_exactly_one_in_rest():
    assert held_list_view.split([1, 2, 3, 4, 5], 4) == ([1, 2, 3, 4], [5])


def test_cap_zero_puts_everything_in_rest():
    assert held_list_view.split(["a", "b", "c"], 0) == ([], ["a", "b", "c"])


def test_negative_cap_behaves_as_zero():
    assert held_list_view.split(["a", "b", "c"], -1) == ([], ["a", "b", "c"])
    assert held_list_view.split(["a", "b", "c"], -100) == ([], ["a", "b", "c"])


def test_negative_cap_on_empty_list():
    assert held_list_view.split([], -3) == ([], [])


def test_input_list_is_not_mutated():
    items = ["a", "b", "c", "d", "e"]
    snapshot = list(items)
    held_list_view.split(items, 2)
    held_list_view.split(items, 0)
    held_list_view.split(items, -2)
    held_list_view.split(items, 10)
    assert items == snapshot


def test_shown_and_rest_cover_the_input_exactly_once():
    items = [{"ticker": t} for t in "ABCDEFG"]
    for cap in (0, 1, 3, 7, 9):
        shown, rest = held_list_view.split(items, cap)
        assert shown + rest == items


def test_elements_are_not_copied():
    first, second = {"ticker": "A"}, {"ticker": "B"}
    shown, rest = held_list_view.split([first, second], 1)
    assert shown[0] is first and rest[0] is second


def test_returns_lists():
    shown, rest = held_list_view.split(["a", "b", "c"], 1)
    assert isinstance(shown, list) and isinstance(rest, list)

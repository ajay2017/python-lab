"""R7 C10 (ExitSignalsCachedFail): util.day_cached_or_none caches a real read for
the ET day and never keeps a failed one."""
from datetime import date

import pandas as pd

from stock_analyzer import util

D1 = date(2026, 12, 14)
D2 = date(2026, 12, 15)


def _loader(values):
    calls = []
    it = iter(values)

    def _f():
        calls.append(1)
        return next(it)
    return _f, calls


def test_hit_does_not_call_loader():
    state = {"p_2026-12-14": "cached"}
    f, calls = _loader(["fresh"])
    assert util.day_cached_or_none(state, "p", f, D1) == "cached"
    assert calls == []


def test_miss_calls_loader_once_and_stores():
    state = {}
    f, calls = _loader(["v1", "v2"])
    assert util.day_cached_or_none(state, "p", f, D1) == "v1"
    assert util.day_cached_or_none(state, "p", f, D1) == "v1"
    assert len(calls) == 1
    assert state == {"p_2026-12-14": "v1"}


def test_none_is_not_stored():
    state = {}
    f, calls = _loader([None])
    assert util.day_cached_or_none(state, "p", f, D1) is None
    assert state == {}


def test_retry_after_none_then_success_is_stored():
    state = {}
    f, calls = _loader([None, "ok", "never"])
    assert util.day_cached_or_none(state, "p", f, D1) is None
    assert util.day_cached_or_none(state, "p", f, D1) == "ok"
    assert util.day_cached_or_none(state, "p", f, D1) == "ok"
    assert len(calls) == 2


def test_empty_frame_is_a_real_read_and_is_stored():
    state = {}
    empty = pd.DataFrame()
    f, calls = _loader([empty, pd.DataFrame({"a": [1]})])
    assert util.day_cached_or_none(state, "p", f, D1).empty
    assert util.day_cached_or_none(state, "p", f, D1).empty
    assert len(calls) == 1


def test_new_et_day_is_a_new_key():
    state = {}
    f, calls = _loader(["day1", "day2"])
    assert util.day_cached_or_none(state, "p", f, D1) == "day1"
    assert util.day_cached_or_none(state, "p", f, D2) == "day2"
    assert set(state) == {"p_2026-12-14", "p_2026-12-15"}


def test_prefixes_do_not_collide():
    state = {}
    fa, _ = _loader(["a"])
    fb, _ = _loader(["b"])
    assert util.day_cached_or_none(state, "x", fa, D1) == "a"
    assert util.day_cached_or_none(state, "y", fb, D1) == "b"

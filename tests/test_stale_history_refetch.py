"""YahooCloseLagNoFallback C1: a stale long (unadjusted) history is not kept for the
whole ET day. While the frame Yahoo returned lacks the previous session's bar, it is
re-read every HELD_STOP_STALE_REFETCH_SEC; the stale frame is RETURNED meanwhile
(never a raise, which would trip the negative cache and lose the stale-frame
fallback); a fresh frame is kept for the rest of the day."""
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import held_stop_wiring as hsw
from stock_analyzer import stale_history_refetch as r

AS_OF = date(2026, 12, 23)          # Wed; previous trading day Tue 12-22
TODAY = AS_OF.isoformat()
KEY = ("OKTA", "2y")
STEP = C.HELD_STOP_STALE_REFETCH_SEC


def _frame(last: str, n: int = 30) -> pd.DataFrame:
    idx = pd.bdate_range(end=last, periods=n)
    px = [100.0 + i for i in range(n)]
    return pd.DataFrame({"Open": px, "High": [p + 1 for p in px],
                         "Low": [p - 1 for p in px], "Close": px}, index=idx)


STALE = _frame("2026-12-21")        # Yahoo lag: Tue 12-22's bar is missing
FRESH = _frame("2026-12-22")


class _Fetch:
    """Stands in for the st.cache_data read: `fetch(bucket)`; one scripted answer per
    NEW bucket (a repeat bucket is a cache hit and returns the same answer)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.by_bucket: dict = {}
        self.calls: list = []

    def __call__(self, bucket):
        self.calls.append(bucket)
        if bucket not in self.by_bucket:
            ans = self.answers.pop(0)
            if isinstance(ans, Exception):
                raise ans            # a failure is never cached (st.cache_data)
            self.by_bucket[bucket] = ans
        return self.by_bucket[bucket].copy()


def _get(state, fetch, now, as_of=AS_OF, key=KEY):
    return r.get_history(state, key, as_of, now, fetch)


def test_constant_value_and_it_is_documented():
    assert C.HELD_STOP_STALE_REFETCH_SEC == 900
    arch = open("docs/architecture.md", encoding="utf-8").read()
    assert "`HELD_STOP_STALE_REFETCH_SEC` | 900 |" in arch


def test_freshness_rule_is_the_stop_builders_own():
    # one source of truth: the re-fetch calls a frame stale exactly when the held-stop
    # builder does (R5 C1 `_fresh`)
    assert r._is_fresh is hsw._fresh
    assert not hsw._fresh(STALE, AS_OF) and hsw._fresh(FRESH, AS_OF)


@pytest.mark.parametrize("dt, due", [(0, False), (STEP - 1, False), (STEP, True),
                                     (STEP + 1, True)])
def test_refetch_due_boundary(dt, due):
    assert r.refetch_due(1000.0, 1000.0 + dt) is due


@pytest.mark.parametrize("bad", [None, "x", float("nan")])
def test_refetch_due_unreadable_time_means_due(bad):
    assert r.refetch_due(bad, 1000.0) is True


def test_fresh_frame_is_read_once_and_kept_all_day():
    state, f = {}, _Fetch(FRESH)
    for now in (0, STEP, 10 * STEP, 40 * STEP):
        assert _get(state, f, now).index[-1] == FRESH.index[-1]
    assert f.calls == [0, 0, 0, 0]          # never a new bucket: a cache hit all day


def test_stale_frame_is_returned_and_reread_only_when_due():
    state, f = {}, _Fetch(STALE, STALE, FRESH)
    assert _get(state, f, 0).index[-1] == STALE.index[-1]
    assert _get(state, f, STEP - 1).index[-1] == STALE.index[-1]
    assert f.calls == [0, 0]                # not due: the same bucket (no Yahoo call)
    assert _get(state, f, STEP).index[-1] == STALE.index[-1]
    assert f.calls[-1] == 1                 # due: a new bucket = a real re-read
    out = _get(state, f, 2 * STEP)
    assert f.calls[-1] == 2 and out.index[-1] == FRESH.index[-1]
    # once fresh, kept: no more re-reads however long the day runs
    for now in (3 * STEP, 30 * STEP):
        assert _get(state, f, now).index[-1] == FRESH.index[-1]
    assert f.calls[-2:] == [2, 2]


def test_reread_clock_starts_at_the_reread_not_the_first_read():
    state, f = {}, _Fetch(STALE, STALE, STALE)
    _get(state, f, 0)
    _get(state, f, STEP + 100)              # re-read at STEP+100
    _get(state, f, 2 * STEP + 99)           # 1 s short of the next one
    assert f.calls == [0, 1, 1]
    _get(state, f, 2 * STEP + 100)
    assert f.calls[-1] == 2


def test_failed_reread_returns_the_stale_frame_never_raises():
    state, f = {}, _Fetch(STALE, RuntimeError("yahoo down"), STALE)
    _get(state, f, 0)
    out = _get(state, f, STEP)              # the re-read raises
    assert out.index[-1] == STALE.index[-1]
    # inside the negative-cache window: no fetch at all, still the stale frame
    n = len(f.calls)
    out = _get(state, f, STEP + C.HELD_STOP_UNADJ_NEG_CACHE_SEC - 1)
    assert out.index[-1] == STALE.index[-1] and len(f.calls) == n
    # after it: retried (a failure was never cached, so the same bucket re-fetches)
    _get(state, f, STEP + C.HELD_STOP_UNADJ_NEG_CACHE_SEC)
    assert len(f.calls) == n + 1


def test_first_read_failure_raises_and_is_remembered():
    state, f = {}, _Fetch(RuntimeError("down"), FRESH)
    with pytest.raises(RuntimeError):
        _get(state, f, 0)
    with pytest.raises(RuntimeError):       # negative cache: no fetch attempted
        _get(state, f, C.HELD_STOP_UNADJ_NEG_CACHE_SEC - 1)
    assert f.calls == [0]
    out = _get(state, f, C.HELD_STOP_UNADJ_NEG_CACHE_SEC)
    assert out.index[-1] == FRESH.index[-1]
    # recovered: kept all day, no failure left behind
    assert _get(state, f, 10 * STEP).index[-1] == FRESH.index[-1]


def test_evicted_fresh_entry_with_yahoo_down_hands_back_todays_frame():
    # review NB1: max_entries can evict a fresh entry; a failed re-fetch then hands back
    # the frame already read today (still today's fresh frame), never a raise
    state, f = {}, _Fetch(FRESH)
    _get(state, f, 0)
    f.by_bucket.clear()
    f.answers = [RuntimeError("down")]
    out = _get(state, f, 5)
    assert out.index[-1] == FRESH.index[-1]
    # inside the negative-cache window: no fetch, the same frame
    n = len(f.calls)
    assert _get(state, f, 6).index[-1] == FRESH.index[-1] and len(f.calls) == n


def test_new_day_first_read_failure_raises_never_yesterdays_frame():
    # review NB4a: yesterday's kept frame is never handed back on a new ET day
    state, f = {}, _Fetch(STALE)
    _get(state, f, 0)
    nxt = date(2026, 12, 24)
    f2 = _Fetch(RuntimeError("down"))
    with pytest.raises(RuntimeError):
        _get(state, f2, 1, as_of=nxt)


def test_stale_reread_keeps_a_newer_kept_frame_over_an_older_answer():
    # review NB2: a re-read whose last completed bar is OLDER than the kept frame's
    # never replaces it (the stop would be built from worse data)
    older = _frame("2026-12-18")
    state, f = {}, _Fetch(STALE, older, STALE)
    _get(state, f, 0)
    out = _get(state, f, STEP)              # Yahoo hands back a frame ending 12-18
    assert out.index[-1] == STALE.index[-1]
    # the re-read still counts: the next one is a full step later, not immediate
    _get(state, f, 2 * STEP - 1)
    assert f.calls == [0, 1, 1]
    _get(state, f, 2 * STEP)
    assert f.calls[-1] == 2


def test_stale_reread_with_the_same_last_bar_takes_the_new_frame():
    # review NB4b: an equal-dated re-read replaces the kept frame (Yahoo may correct a value)
    corrected = STALE.copy()
    corrected.iloc[-1, corrected.columns.get_loc("Close")] = 555.0
    state, f = {}, _Fetch(STALE, corrected, RuntimeError("down"))
    _get(state, f, 0)
    assert _get(state, f, STEP)["Close"].iloc[-1] == 555.0
    # and the kept fallback is the new one: a failed re-read hands back 555
    assert _get(state, f, 2 * STEP)["Close"].iloc[-1] == 555.0


def test_a_failure_never_overwrites_a_fresh_entry_another_read_just_wrote():
    # review NB3: two reads of one key at once; B writes a fresh entry while A's fetch is
    # in flight and then fails. A's failure must not stamp the negative cache over B's.
    state = {}
    _get(state, _Fetch(STALE), 0)

    def racing_fetch(bucket):
        state[KEY] = {"et_date": TODAY, "bucket": 7, "fetched_at": STEP,
                      "stale": False, "last_df": FRESH.copy(), "failed_at": None}
        raise RuntimeError("down")

    _get(state, racing_fetch, STEP)
    assert state[KEY]["bucket"] == 7 and state[KEY]["failed_at"] is None
    hit = _Fetch(FRESH)
    hit.by_bucket[7] = FRESH
    assert _get(state, hit, STEP + 1).index[-1] == FRESH.index[-1]
    assert hit.calls == [7]                 # B's fresh entry is used, no negative cache


def test_new_et_day_starts_over_at_bucket_zero():
    state, f = {}, _Fetch(STALE)
    _get(state, f, 0)
    nxt = date(2026, 12, 24)
    f2 = _Fetch(_frame("2026-12-23"))
    _get(state, f2, 1, as_of=nxt)
    assert f2.calls == [0]                  # a new day's key: bucket 0 (et_date is in the key)


def test_keys_are_independent():
    state, fa, fb = {}, _Fetch(STALE, STALE), _Fetch(FRESH)
    _get(state, fa, 0, key=("OKTA", "2y"))
    _get(state, fb, 0, key=("META", "2y"))
    _get(state, fa, STEP, key=("OKTA", "2y"))
    _get(state, fb, STEP, key=("META", "2y"))
    assert fa.calls == [0, 1] and fb.calls == [0, 0]


def test_returned_frame_is_a_copy_callers_cannot_poison_the_fallback():
    state, f = {}, _Fetch(STALE, RuntimeError("down"))
    out = _get(state, f, 0)
    out.iloc[-1, out.columns.get_loc("Close")] = -1.0
    back = _get(state, f, STEP)             # the failed re-read hands back the kept frame
    assert back["Close"].iloc[-1] == STALE["Close"].iloc[-1]
    back.iloc[-1, back.columns.get_loc("Close")] = -2.0
    again = _get(state, f, STEP + 1)        # inside the negative-cache window
    assert again["Close"].iloc[-1] == STALE["Close"].iloc[-1]


def test_weekend_visit_with_fridays_bar_is_fresh():
    sat = date(2026, 12, 19)                # prev trading day Fri 12-18
    state, f = {}, _Fetch(_frame("2026-12-18"))
    for now in (0, STEP, 5 * STEP):
        _get(state, f, now, as_of=sat)
    assert f.calls == [0, 0, 0]


def test_holiday_visit_with_the_last_session_is_fresh():
    xmas = date(2026, 12, 25)               # NYSE closed; prev trading day Thu 12-24
    state, f = {}, _Fetch(_frame("2026-12-24"))
    for now in (0, STEP, 5 * STEP):
        _get(state, f, now, as_of=xmas)
    assert f.calls == [0, 0, 0]

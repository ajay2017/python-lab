"""YahooCloseLagNoFallback C1: re-read a stale long history instead of keeping it all day.

The held-position stop is built from a long, dividend-unadjusted Yahoo history that the
app caches for the whole ET day. When Yahoo is behind (the previous session's daily bar
is missing) that STALE frame used to be kept until midnight, so Home kept old stops even
after Yahoo filled the gap. Here, while the frame is stale (by the stop builder's own
`held_stop_wiring._fresh` rule), it is re-read every HELD_STOP_STALE_REFETCH_SEC; the
stale frame is RETURNED meanwhile and staleness never raises (a raise would trip the
negative cache and lose the stale-frame fallback). A fresh frame is kept all ET day.

The re-read is driven by a `bucket` int passed to the caller's cached read: a new bucket
is a new cache key, hence a real Yahoo call; the same bucket is a cache hit. A failed
read raises (st.cache_data never stores an exception) and is remembered for
HELD_STOP_UNADJ_NEG_CACHE_SEC; a failed RE-read hands back the kept stale frame.

The last good frame read today is kept per key (`last_df`, fresh or stale): a failed read
hands it back, and a stale re-read never swaps in a frame whose last completed bar is
OLDER than the kept one's.

Pure and streamlit-free: the caller owns `state` (a per-process dict) and the cached read.
"""
import math
import threading
from datetime import date

from stock_analyzer import constants as _C
from stock_analyzer import held_stop as _hs
from stock_analyzer import history_holes as _hh
from stock_analyzer.held_stop_view import neg_cache_active
from stock_analyzer.held_stop_wiring import _fresh as _is_fresh   # one freshness rule: the stop builder's own

_LOCK = threading.Lock()


def refetch_due(fetched_at, now) -> bool:
    """True when a stale frame read at `fetched_at` is due a re-read at `now` (epoch
    seconds). An unreadable time (None, non-numeric, NaN) is due. Never raises."""
    try:
        dt = float(now) - float(fetched_at)
    except (TypeError, ValueError):
        return True
    if not math.isfinite(dt):
        return True
    return dt >= _C.HELD_STOP_STALE_REFETCH_SEC


def _blank(et_date: str) -> dict:
    return {"et_date": et_date, "bucket": None, "fetched_at": None,
            "stale": False, "last_df": None, "failed_at": None}


def _older(df, kept, as_of: date) -> bool:
    """True when `df`'s last completed bar is EARLIER than `kept`'s (a frame with no
    completed bars counts as oldest). Never raises: on any error, False (take `df`)."""
    try:
        kb = _hs.completed_bars(kept, as_of)
        if len(kb) == 0:
            return False
        nb = _hs.completed_bars(df, as_of)
        return len(nb) == 0 or nb.index[-1] < kb.index[-1]
    except Exception:
        return False


def _is_fresh_frame(df, as_of: date) -> bool:
    """The one freshness rule for the stale / fresh decision (new read AND cache hit): the
    stop builder's own last-bar rule, AND the last completed bar is not inside the shadow of
    a trading day missing from the history (HistoryHoleInvisible): such a frame is re-read
    every HELD_STOP_STALE_REFETCH_SEC so a Yahoo backfill reaches Home. Never raises."""
    if not _is_fresh(df, as_of):
        return False
    try:
        return not _hh.live_gap(_hs.completed_bars(df, as_of).index,
                                int(_C.HELD_STOP_GAP_SHADOW_BARS))
    except Exception:
        return True


def get_history(state: dict, key, as_of: date, now: float, fetch):
    """The long history for `key` on ET day `as_of`. `fetch(bucket)` is the caller's cached
    read (a DataFrame, or it raises). Returns the frame; raises only when no frame from
    today exists and the read fails (the caller's own fallback then takes over)."""
    today = as_of.isoformat()
    with _LOCK:                                     # state reads/writes only, never during fetch
        raw = state.get(key)
    e = raw if raw is not None and raw.get("et_date") == today else None   # yesterday's: start over
    if e is not None and neg_cache_active(e.get("failed_at"), now):
        if e.get("last_df") is not None:
            return e["last_df"].copy()
        raise RuntimeError("unadjusted history fetch failed recently")

    if e is None or e.get("bucket") is None:
        bucket, new_read = 0, True
    elif e.get("stale") and refetch_due(e.get("fetched_at"), now):
        bucket, new_read = e["bucket"] + 1, True
    else:
        bucket, new_read = e["bucket"], False       # a cache hit

    try:
        df = fetch(bucket)
    except Exception:
        # Keep bucket / fetched_at / last_df so the next due re-read retries the same
        # bucket + 1 (a failure is never cached, so it really re-fetches). Stamp the failure
        # only if no other read replaced the entry meanwhile (every write replaces the dict).
        with _LOCK:
            cur = state.get(key)
            if cur is raw or (e is None and (cur is None or cur.get("et_date") != today)):
                state[key] = {**(e if e is not None else _blank(today)), "failed_at": now}
                kept = None if e is None else e.get("last_df")
            else:
                cur_today = cur is not None and cur.get("et_date") == today
                kept = (cur.get("last_df") if cur_today else None)
                if kept is None and e is not None:
                    kept = e.get("last_df")
        if kept is not None:
            return kept.copy()
        raise

    kept = e.get("last_df") if e is not None else None
    if new_read:
        fresh = _is_fresh_frame(df, as_of)
        if not fresh and kept is not None and _older(df, kept, as_of):
            df = kept.copy()                        # never swap in an older frame (still counts as a re-read)
        with _LOCK:
            state[key] = {"et_date": today, "bucket": bucket, "fetched_at": now,
                          "stale": not fresh, "last_df": df.copy(), "failed_at": None}
    else:
        if e.get("stale") and kept is not None and _older(df, kept, as_of):
            df = kept.copy()                        # the cached bucket holds the older answer
        if e.get("failed_at") is not None:
            with _LOCK:
                state[key] = {**e, "failed_at": None}
    return df

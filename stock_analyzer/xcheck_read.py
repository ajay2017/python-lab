"""XcheckRateLimitCachedClean (H · failed-read money, P1): when a price cross-check read counts
as checked and whether it may be cached. Lane B's ESDP spec v4 §1
(c:/tmp/planner_1230/esdp_spec_v4.md) fixes the four rules; the app uses them now and the cron's
ESDP C1 later:

  1. always keep the rows that came back (a measured name keeps its dispute record);
  2. a fault is only a rise in `rate_limits` (primary + validator) across THIS call; an
     unreadable counter is a fault; a held name with no row is unchecked (structural);
  3. a faulted read is used for the render but is not cached;
  4. `{}` with held names: a fault -> "failed" (None + the "couldn't run" caption); no fault ->
     "ran_empty" (cached, every held name unchecked).

Pure: no streamlit, no app imports, no provider imports (`get_health` is injected).
"""
from __future__ import annotations


class UncachedRead(Exception):
    """Carries a read that must be used this render but never cached (it was rate-limited)."""

    def __init__(self, result):
        self.result = result
        super().__init__("cross-check read not cached: rate-limited")


def fault_count(get_health, sources) -> int | None:
    """Sum of `rate_limits` over `sources`; None when there is no source to read or any
    counter is unreadable (an exception, a missing key, a non-int value). Never raises."""
    try:
        if not sources:
            return None
        total = 0
        for s in sources:
            v = get_health(s)["rate_limits"]
            if not isinstance(v, int) or isinstance(v, bool):
                return None
            total += v
        return total
    except Exception:
        return None


def _norm(t) -> str:
    return str(t).strip().upper()


def _held_list(held) -> list[str]:
    return sorted({_norm(t) for t in (held or []) if t is not None and _norm(t)})


def outcome(rows, held, *, faults_before, faults_after, layer_on) -> dict:
    """`{"state", "unchecked", "rate_limited"}` for one read. State is "off" (layer off),
    "failed" (no usable read), "ran_empty" (`{}`, no fault: every held name unchecked), "partial"
    (some held names have no row) or "ran"."""
    if not layer_on:
        return {"state": "off", "unchecked": [], "rate_limited": False}
    held_set = _held_list(held)
    rate_limited = (faults_before is None or faults_after is None
                    or faults_after > faults_before)
    if not isinstance(rows, dict):
        return {"state": "failed", "unchecked": held_set, "rate_limited": rate_limited}
    have = {_norm(k) for k in rows}
    unchecked = [t for t in held_set if t not in have]
    if not rows and held_set:
        state = "failed" if rate_limited else "ran_empty"
    elif not held_set:
        state = "ran"
    elif unchecked:
        state = "partial"
    else:
        state = "ran"
    return {"state": state, "unchecked": unchecked, "rate_limited": rate_limited}


def cacheable(oc) -> bool:
    """True only for a read that ran (or ran empty / partial) without a rate-limit fault."""
    return oc["state"] in ("ran", "ran_empty", "partial") and not oc["rate_limited"]


def unchecked_line(unchecked, held) -> str | None:
    """Home's caption for held names with no cross-check reading (None when there are none)."""
    if not unchecked:
        return None
    un = sorted({_norm(t) for t in unchecked})
    held_set = set(_held_list(held))
    if held_set and held_set <= set(un):
        return ("No cross-check reading for any holding: every stop call stands on the price "
                "history's close (🔴 Act Today).")
    if len(un) == 1:
        return (f"No cross-check reading for {un[0]}: its stop call stands on the price "
                "history's close (🔴 Act Today).")
    return (f"No cross-check reading for {', '.join(un)}: their stop calls stand on the price "
            "history's close (🔴 Act Today).")

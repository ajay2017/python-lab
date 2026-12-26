"""A7 C2f (GrowHeldListResiduals): the pure first-K / rest split behind every capped held block
on Grow Today.

Each held block draws its first K names as before; the rest go into a collapsed
"...and N more" expander, so a name counted in the Brief's shown set is always drawn somewhere.
K is a display count, not policy. Pure: no Streamlit, no I/O.
"""
from __future__ import annotations


def split(items, cap):
    """(shown, rest): the first ``cap`` items and the remainder. A non-list (None / a legacy
    value) comes back as ([], []); cap < 0 is treated as 0; items are never copied or mutated."""
    if not isinstance(items, list):
        return [], []
    n = max(int(cap), 0)
    return items[:n], items[n:]

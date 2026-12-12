"""
One reading of the journal's `followed_signal` field.

The Log Trade journal stores it as text: "yes", "no" or "discretionary" (owner S2,
docs/plans/r7-failed-reads.md C7), or NULL. Readers that compared it as a bool, or
lower-cased it a different way each time, disagreed about the same row; this is the
single normaliser they share.

  True / False       pass through;
  "yes" / "no"       -> True / False (case and surrounding space ignored);
  "discretionary", blank, None, NaN or anything else -> None (not a yes/no answer).

None means "no answer", never "no": a caller must not read it as False.

Pure / no Streamlit / no DB.
"""

from __future__ import annotations

import numpy as np


def normalise(v) -> "bool | None":
    """True / False / None per the module docstring."""
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s == "yes":
            return True
        if s == "no":
            return False
    return None

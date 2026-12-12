"""R7 C2: what the EOD pullback email's "book carries ~N% today" line was measured on.

The pullback figure is `fragility.mult x index_pct`, a beta-weighted estimate built
from the priced part of the book. On a night when some held name had no live closing
price (or the lane could not verify which were priced), the line is KEPT (owner Q12,
2026-12-12, in line with the RiskNoPriceShare rule: keep the survivor figure and say
what it was measured on) and a caveat is added under it. This module decides only
WHETHER a caveat is due and what it names; the wording lives in `notify`.

Pure: no I/O, never raises. A bad input reads as "could not verify" (the safe side).
"""
from __future__ import annotations


def _clean_names(values) -> "list[str] | None":
    """Sorted, de-duplicated, upper-cased, stripped tickers; None when `values` is
    not a list/tuple/set (i.e. the list could not be read)."""
    if not isinstance(values, (list, tuple, set, frozenset)):
        return None
    return sorted({str(t).strip().upper() for t in values if t is not None and str(t).strip()})


def state(*, held, unpriced, coverage_unverified, saved_copy=None) -> dict:
    """Return {"caveat", "names", "saved", "n_measured", "n_held", "unverified"}.

    held                 list of held tickers, or None when the held list is unknown.
    unpriced             held names with NO live closing price (not in the book
                         figure), or None when the held list couldn't be verified.
    coverage_unverified  True when the EOD couldn't build the price coverage although
                         the held list is real (the `held_coverage_unverified` case).
    saved_copy           names priced only from a saved copy (the engine's
                         `eod_withheld`). They HAVE a price in the book table, so they
                         ARE inside the figure; they are listed in "saved", never in
                         "names", and never reduce `n_measured`. None reads as [].

    A no-price name that is not in a known held list means the inputs disagree, so the
    state reads as unverified rather than printing a self-contradictory count.
    """
    try:
        held_set = _clean_names(held)
        names = _clean_names(unpriced)
        saved = _clean_names(saved_copy) if saved_copy is not None else []
        if saved is None:
            saved = []
            bad_saved = True
        else:
            bad_saved = False
        unverified = names is None or bool(coverage_unverified) or bad_saved
        names = names or []
        if held_set is not None and not set(names) <= set(held_set):
            unverified = True
        n_held = len(held_set) if held_set is not None else None
        n_measured = (n_held - len(set(names) & set(held_set))
                      if held_set is not None else None)
        return {
            "caveat": bool(unverified or names or saved),
            "names": names,
            "saved": saved,
            "n_measured": n_measured,
            "n_held": n_held,
            "unverified": bool(unverified),
        }
    except Exception:
        return {"caveat": True, "names": [], "saved": [], "n_measured": None,
                "n_held": None, "unverified": True}

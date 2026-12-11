"""Pure helpers for what the exit_signals writers record (R6 C1, ExitSignalsCachedPrice).

A deterioration signal computed from a SAVED price copy (the live read failed and the
bundle carries `stale_as_of`) is still recorded: the live protective surfaces read these
rows (the 09:45 email's exit block, its fingerprint, the Trade Journal's "matches an
active TRIM signal" caption), and `exit_velocity` (the premarket velocity alert) reads only
`composite_score`, so dropping the row would hide a computed exit.

What must not be recorded is the saved copy's price-derived figures as if they were the
day's own reading. `protective_track_record` anchors a signal on the earliest PRICED row
for a (ticker, signal_type), so a stale `price_at_signal` would become the anchor of its
measured outcome. `scrub_for_saved_copy` therefore nulls the five price-derived columns and
keeps everything else (`signal_type`, `composite_score`, ticker, date). The save's
coalesce (`db.save_exit_signals_batch`) then fills a NULL from any live same-day row, and
a later live row can still supply the price.

No DDL: the columns already exist and are nullable.
"""
from __future__ import annotations

# The columns derived from the price series. Everything else on the row (ticker,
# signal_date, signal_type, composite_score) is kept.
PRICE_DERIVED_FIELDS: tuple = (
    "price_at_signal", "dd_from_peak_pct", "pnl_pct", "below_ma_count", "rel_strength",
)


def scrub_for_saved_copy(row: dict, price_cached: bool) -> dict:
    """Return a copy of an exit_signals row; when `price_cached`, the five price-derived
    columns are None. Never mutates `row`. A non-cached row comes back unchanged (as a
    copy)."""
    out = dict(row)
    if price_cached:
        for field in PRICE_DERIVED_FIELDS:
            out[field] = None
    return out

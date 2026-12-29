"""Gate registry — frozen, APPEND-ONLY id → human label map.

Only ids the capture half (gate_ledger.py) can actually emit are listed here.
To add a new id: (1) add it here, (2) add a §2A.3 row in docs/requirements.md.
The anti-rot test (tests/test_gate_registry.py) will fail if an id is present
here but missing from the §2A.3 table — that is the intended behaviour.

These are IDENTIFIERS, not thresholds. Do NOT put this in constants.py.
APPEND-ONLY: never rename or remove an existing id. The gate_suppressions table
uses these as a foreign-key-like string, and a rename silently orphans history.
"""
from __future__ import annotations

from stock_analyzer.constants import (
    DETERIORATION_EXIT_DD_CEILING, DETERIORATION_EXIT_DD_PCT, DETERIORATION_TREND_MA)

# Gate id → short human label.
# Only ids the capture half actually emits; do NOT invent entries for gates
# the ledger never writes.
GATE_IDS: dict[str, str] = {
    "G-01": "Risk Advisor beta / Sharpe driver → add-to-winner suppressed",
    "G-04": "Single-name ceiling → add-to-winner suppressed",
    "G-07": "Imminent HIGH macro → new pick suppressed",
    "G-09": "Rebalancer drift-overweight → add-to-winner suppressed",
    "G-16": "Sector hard cap → pick or add-to-winner suppressed",
    "G-20": "Early-deterioration WATCH → add-to-winner suppressed",
    "G-23": "Bear-day tone → all new entries deferred",
    "G-24": "Post-add cooldown → add-to-winner suppressed",
    # Roadmap B2 (2026-09-13) — Watchlist/Rebalancer/Analysis gates, none of
    # which flow through grow_today; see gate_ledger.py's three new builders.
    "G-02": "Risk Advisor beta / Sharpe driver → Rebalancer ADD suppressed",
    "G-05": "Sector at hard ceiling (35%) → Watchlist ENTER_NOW downgraded to NEAR_ENTRY",
    "G-06": "Portfolio β + ticker β both breached → Watchlist ENTER_NOW downgraded to NEAR_ENTRY",
    "G-13": "ENTER_NOW without validated R:R → Watchlist downgraded to NEAR_ENTRY",
    "G-18": "Held position stop breached → Analysis add-to-position sizing suppressed",
    "G-25": "New correlation cluster → add-to-winner suppressed",
    "G-26": "Standing danger-tier correlated pair → add-to-winner suppressed",
    # Shared new-entry check (chunk 3) — Watchlist ENTER_NOW held by the entry check.
    "G-28": "Imminent HIGH macro → Watchlist ENTER_NOW held",
    "G-29": "Bear-day tone → Watchlist ENTER_NOW deferred",
    # Shared new-entry check chunk 7b / N-B2 (2026-10-18) — Grow Today news hold.
    "G-30": "Negative news → Grow Today new pick skipped / add held",
    # S-D (2026-10-19) — the caps bind on the whole position after an add.
    "G-31": "Add would leave no room under the single-name / net-capital cap for the whole position → Grow Today add held",
    # Readout-definitions batch 2 (G06LaneMerged, 2026-11-28): Grow Today's portfolio-beta
    # holds got their own id so the Watchlist downgrade (G-06) and the Grow Today hold
    # are graded as the separate populations they are.
    "G-06g": "Portfolio β + ticker β both breached → Grow Today new pick / add held",
    # Entry-holds Batch A1 (2026-11-30): the S&P 500 trend label (Weakening / Falling at the
    # last completed close) holds new entries. The Watchlist id and Grow Today's lettered id
    # are graded as the separate populations they are (the G-06 / G-06g precedent).
    "G-37": "S&P 500 trend Weakening or Falling → Watchlist ENTER_NOW held",
    "G-37g": "S&P 500 trend Weakening or Falling → Grow Today new pick / ETF pick / add held",
    # ClusterWeightUncapped C2a (2026-12-20): a correlated group at or above GROUP_CEILING holds
    # new buys into it. Watchlist id and Grow Today's lettered id (the G-37 / G-37g precedent).
    "G-39": "Correlated group at or above the group cap → Watchlist ENTER_NOW downgraded to NEAR_ENTRY",
    "G-39g": "Correlated group at or above the group cap → Grow Today new pick / ETF pick / add held",
    # B3 / entry timing C1 (2026-12): a not-held new entry outside Grow Today's lane, held while
    # its price is more than ENTRY_STRETCH_MAX_ATR (3.5) ATRs above its 20-day average.
    "G-40": "Price more than 3.5 ATRs above its 20-day average (completed bars) → Watchlist ENTER_NOW held",
    # EtfBuyBarSplit C4 (2026-12-29, owner Q2): a SHADOW count, not a gate that holds a call by
    # itself on a page. Never graded by alpha (see SHADOW_GATE_IDS).
    "G-41": ("Fund up-day rule, SHADOW count only (EtfBuyBarSplit Q2): a registry fund that cleared "
             "every other fund leg on a flat session; plus one per-session marker row; never "
             "graded by alpha"),
    # D1 C2 (2026-12-29, owner D1 / Q1 = the line): a not-held new entry is held while its OWN chart
    # reads EXIT (no benchmark, completed bars). Written only for a stock, and only when it is the sole
    # hold on the card (a name behind G-37 / G-40 writes that row). Grow Today's lettered id is C3.
    "G-42": (f"Own chart reads EXIT (a {DETERIORATION_EXIT_DD_PCT:g}-{DETERIORATION_EXIT_DD_CEILING:g}% "
             f"drop from the 3-month high, ATR-scaled, and below the {DETERIORATION_TREND_MA}-day "
             "average; completed bars) → Watchlist ENTER_NOW held"),
    # D1 C3 (2026-12-29): the same own-chart rule on Grow Today, held where the slots fill (the next
    # candidate fills the slot). A stock's firm hold only: a fund's hold and the unread abstention
    # carry no gate id and write no row.
    "G-42g": (f"Own chart reads EXIT (a {DETERIORATION_EXIT_DD_PCT:g}-{DETERIORATION_EXIT_DD_CEILING:g}% "
              f"drop from the 3-month high, ATR-scaled, and below the {DETERIORATION_TREND_MA}-day "
              "average; completed bars) → Grow Today new pick held"),
}

# Gate ids whose rows are a measure-only SHADOW count (ledger lane "shadow"): no alpha grade, never
# a held call, never a "held back" tag, never a gate card. The single source for every reader.
SHADOW_GATE_IDS: frozenset = frozenset({"G-41"})

# The ledger lane a shadow row is written under (gate_ledger._BUCKET_LANES).
SHADOW_LANE = "shadow"


def is_shadow_row(row) -> bool:
    """True for a gate_suppressions row that is a shadow count (lane "shadow", or a shadow gate id).
    Never raises; a non-mapping is not a shadow row. Every reader of the ledger that counts, grades
    or tags rows skips these (EtfBuyBarSplit C4)."""
    try:
        lane = row.get("lane")
        gid = row.get("gate_id")
    except Exception:
        return False
    if isinstance(lane, str) and lane.strip().lower() == SHADOW_LANE:
        return True
    return isinstance(gid, str) and gid.strip() in SHADOW_GATE_IDS

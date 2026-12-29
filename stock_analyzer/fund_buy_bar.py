"""
The one fund buy bar every buy surface reads (EtfBuyBarSplit; owner answers
Q1-Q3, 2026-12-28; plan: the planner's build spec of the same date).

Before this module the fund bar lived only inside Grow Today's
`etf_candidates.etf_newpick_eligible` (composite of COMPOSITE_STRONG_BUY or
more, fund assets at or above ETF_AUM_THIN_FLOOR_USD, up days only), while the
pages (📈 Analysis, 🏠 Research, the 🔍 Scanner relay, the 📄 report) bought a
fund on the generic equity-style checks alone. Two voices, one name. This
module is the single home of the fund legs, so Grow and the pages cannot
drift apart:

  - `score_legs`  the data and score legs (composite readable, fund size
                  readable and at or above the floor, composite at or above
                  the strong-buy bar), in Grow's order, first failure wins.
  - `up_day_leg`  the up-day leg (tone "bull" only).

C1 (this change) holds just these two pure functions; Grow's
`etf_newpick_eligible` delegates legs 6-9 to them with its legacy reason
strings unchanged. C2a / C2b add the page checks (`check_fund_bar`,
`check_fund_up_day`, the hold wording and the wiring into
`entry_eligibility.DEFAULT_CHECKS`) on top of the same legs.

Pure and never raises: every public function body sits in try/except and
returns the safe state. A fund whose data cannot be read is "unread" (a
no-decision state the caller must speak), never silently clear; a value that
is not a fund at all is "not_fund", so a stock is never frozen by this module.

Import discipline: this module must NOT import entry_eligibility,
entry_rr_hold, etf_candidates or buy_decision (etf_candidates imports it, and
entry_eligibility cannot import entry_rr_hold: import cycle).
"""
from __future__ import annotations

import math

from stock_analyzer.constants import (
    COMPOSITE_STRONG_BUY,
    ETF_AUM_THIN_FLOOR_USD,
)
from stock_analyzer.asset_type import ASSET_TYPE_ETF

LEG_TOTAL_UNREAD = "total_unread"   # etf_total None / non-numeric / non-finite
LEG_AUM_UNREAD = "aum_unread"       # etf_facts None / total_assets None / non-numeric / NaN
LEG_AUM_LOW = "aum_low"             # total_assets < ETF_AUM_THIN_FLOOR_USD (at the floor passes)
LEG_SCORE = "score"                 # etf_total < COMPOSITE_STRONG_BUY (at the bar passes)
LEG_UP_DAY = "up_day"               # tone != "bull" (a None tone counts as not bull)


def is_fund(bundle) -> bool:
    """True only for a dict bundle classified as an ETF. None, {}, a non-dict
    and a legacy bundle with no asset_type are all False. Never raises."""
    try:
        return isinstance(bundle, dict) and bundle.get("asset_type") == ASSET_TYPE_ETF
    except Exception:
        return False


def _legs(state: str, leg: "str | None", total=None, aum=None) -> dict:
    return {"state": state, "leg": leg, "values": {"total": total, "aum": aum}}


def _read_total(bundle) -> "float | None":
    """The composite as a finite float, else None (unreadable)."""
    raw = bundle.get("etf_total")
    if raw is None:
        return None
    try:
        total = float(raw)
    except (TypeError, ValueError):
        return None
    return total if math.isfinite(total) else None


def _read_aum(bundle) -> "float | None":
    """Fund total assets as a float, else None (unreadable). An unreadable
    value never reads as "fine": the caller fails closed (owner decision D-A)."""
    try:
        facts = bundle.get("etf_facts")
        # Explicit is-None check, not `... or {}`: a published None must stay
        # distinguishable from an empty dict (OFFLINE_SENTINEL_COLLAPSE).
        raw = facts.get("total_assets") if facts is not None else None
        if raw is None:
            return None
        aum = float(raw)
    except Exception:
        return None
    return aum if aum == aum else None  # NaN is unreadable


def score_legs(bundle) -> dict:
    """The fund's data and score legs, in Grow's order (composite readable,
    then fund size, then the composite bar). First failure wins.

    Returns {"state", "leg", "values": {"total", "aum"}} where state is:
      "not_fund"  not a fund (leg None); the caller owns the non-fund path.
      "unread"    LEG_TOTAL_UNREAD or LEG_AUM_UNREAD: no decision possible.
      "hold"      LEG_AUM_LOW or LEG_SCORE: a policy failure.
      "clear"     every leg passes (leg None).
    `values["total"]` / `values["aum"]` are the floats read (None if unread or
    not reached). Never raises: a fund that blows up mid-read is "unread".
    """
    try:
        if not is_fund(bundle):
            return _legs("not_fund", None)
    except Exception:
        return _legs("not_fund", None)
    try:
        total = _read_total(bundle)
        if total is None:
            return _legs("unread", LEG_TOTAL_UNREAD)
        aum = _read_aum(bundle)
        if aum is None:
            return _legs("unread", LEG_AUM_UNREAD, total=total)
        if aum < ETF_AUM_THIN_FLOOR_USD:
            return _legs("hold", LEG_AUM_LOW, total=total, aum=aum)
        if total < COMPOSITE_STRONG_BUY:
            return _legs("hold", LEG_SCORE, total=total, aum=aum)
        return _legs("clear", None, total=total, aum=aum)
    except Exception:
        return _legs("unread", LEG_TOTAL_UNREAD)


def up_day_leg(tone) -> dict:
    """The up-day leg: only tone "bull" passes; "flat", "bear", None, "" and
    anything else hold. Returns {"state": "clear"|"hold", "leg": LEG_UP_DAY|None}.
    Never raises (an unjudgeable tone holds)."""
    try:
        if tone == "bull":
            return {"state": "clear", "leg": None}
    except Exception:
        pass
    return {"state": "hold", "leg": LEG_UP_DAY}

"""Pillar ceiling: why a strong price trend still isn't a Buy, and the off-plan Journal note.

Pure, no I/O, no streamlit. Two display-only decisions share one number:

  * `ceiling(bq, val)`: the best composite a name can reach when Technical and Sentiment are
    both 100 (`COMPOSITE_WEIGHTS`; business quality and valuation as measured).
  * `trend_cap_note(bundle)`: MomentumNoFundamentalsLabel. A name whose Technical pillar is at
    or above the Buy line (`COMPOSITE_BUY`, the existing bar, no new constant) but whose
    ceiling is below it can't be a Buy however hard it runs; the note says so, naming the
    pillars ("Technical", "business quality"), never "Momentum" and never a calibration figure.
  * `off_plan_buy_note(ticker, bundle, ...)`: JournalOffPlanBuy. On the Trade Journal BUY
    confirm, one line saying the app doesn't rate the name a Buy (awareness only: it blocks
    nothing and pre-selects nothing). An unreadable bundle says so ("unread"), never silence.
  * `read_label(fetched_at)`: the bundle's read time as an ET clock label for that line.

An unmeasured pillar is a fabricated neutral 50 in the bundle, so both notes speak only when
`pillar_availability.verdict_basis(bundle)` is "equity" and the three availability flags
(`t_available`, `bq_available`, `val_available`) are true. ETF and withheld bundles get no
note (out of scope: a fund's composite is a different blend).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timezone

from stock_analyzer import asset_type, market_time
from stock_analyzer.constants import COMPOSITE_BUY, COMPOSITE_WEIGHTS
from stock_analyzer.pillar_availability import verdict_basis


def ceiling(bq: float, val: float) -> float:
    """The best composite reachable with Technical and Sentiment at 100, one decimal."""
    w = COMPOSITE_WEIGHTS
    return round(
        100 * (w["technical"] + w["sentiment"])
        + w["business_quality"] * bq + w["valuation"] * val, 1)


def _num(v) -> float | None:
    """A finite float, else None (never a fabricated default)."""
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _equity(bundle: dict) -> bool:
    """The equity composite stands (never an ETF: a fund's composite is a different blend)."""
    return (verdict_basis(bundle) == "equity"
            and bundle.get("asset_type") != asset_type.ASSET_TYPE_ETF)


def _flag(bundle: dict, key: str) -> bool:
    """An availability flag that is PRESENT and true. A missing key is not measured: a label or
    cap clause built on a pillar that may be a fabricated 50 would be a false claim."""
    v = bundle.get(key)
    return v is not None and bool(v)


def _measured(bundle: dict) -> bool:
    """Equity basis with all three pillars really measured (flags present and true)."""
    return (_equity(bundle)
            and _flag(bundle, "t_available")
            and _flag(bundle, "bq_available")
            and _flag(bundle, "val_available"))


def _bq_val(bundle: dict) -> tuple[float | None, float | None]:
    bq = _num(bundle.get("bq_score", bundle.get("f_score")))
    return bq, _num(bundle.get("val_score"))


def trend_cap_note(bundle) -> str | None:
    """The "strong trend, capped composite" label, or None when it doesn't apply."""
    if not isinstance(bundle, dict) or not bundle or not _measured(bundle):
        return None
    t = _num(bundle.get("t_score"))
    bq, val = _bq_val(bundle)
    if t is None or bq is None or val is None or t < COMPOSITE_BUY:
        return None
    cap = ceiling(bq, val)
    if cap >= COMPOSITE_BUY:
        return None
    return (f"Price trend strong (Technical {t:.1f}), but the app doesn't buy this by design: "
            f"business quality {bq:.1f} and valuation {val:.1f} cap the composite at "
            f"{cap:.1f}, under the Buy line ({COMPOSITE_BUY:g}).")


def off_plan_buy_note(ticker, bundle, *, read_at_et_label: str | None = None,
                      trade_date: date | None = None, today: date | None = None) -> dict | None:
    """The Journal BUY-confirm note: {"kind": "unread" | "cap" | "below", "text": str}, or None.

    None when the name is an ETF / withheld, or its composite is at or above the Buy line.
    `read_at_et_label` is the text shown in parentheses after the composite (from
    `read_label_for`: "read 2:41 PM ET Dec 2" or "from a saved copy of Dec 1"). The note
    describes the app's CURRENT rating, so when `trade_date` is given and is not `today`
    (ET) it says so: a back-dated buy may have been rated differently on its own day. It
    never says whose decision the buy was: the record's followed-signal field decides that."""
    if today is None:
        today = market_time.today_et()
    tk = str(ticker or "").strip().upper()
    if not isinstance(bundle, dict) or not bundle:
        return {"kind": "unread", "text": f"Couldn't read the app's current rating for {tk}."}
    if not _equity(bundle):
        return None
    total = _num(bundle.get("total"))
    if total is None:
        return {"kind": "unread", "text": f"Couldn't read the app's current rating for {tk}."}
    if total >= COMPOSITE_BUY:
        return None
    asof = f" ({read_at_et_label})" if read_at_et_label else ""
    dated = (" This is today's rating, not the trade date's."
             if trade_date is not None and trade_date != today else "")
    bq, val = _bq_val(bundle)
    if _measured(bundle) and bq is not None and val is not None:
        cap = ceiling(bq, val)
        if cap < COMPOSITE_BUY:
            return {"kind": "cap", "text": (
                f"{tk} composite {total:.1f}{asof}. The app doesn't rate this a Buy: business "
                f"quality {bq:.1f} and valuation {val:.1f} cap it at {cap:.1f}, under the Buy "
                f"line ({COMPOSITE_BUY:g}).{dated}")}
    return {"kind": "below", "text": (
        f"{tk} composite {total:.1f}{asof} is under the Buy line ({COMPOSITE_BUY:g}) at this "
        f"reading.{dated}")}


def read_label(fetched_at) -> str | None:
    """A bundle's `fetched_at` (UTC ISO string or datetime; naive is read as UTC) as an ET
    clock label such as "2:41 PM ET Dec 2", or None when it can't be parsed."""
    try:
        dt = fetched_at if isinstance(fetched_at, datetime) else datetime.fromisoformat(
            str(fetched_at).strip()) if isinstance(fetched_at, str) else None
    except ValueError:
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    et = dt.astimezone(market_time.ET)
    hour12 = et.hour % 12 or 12
    return f"{hour12}:{et.minute:02d} {'AM' if et.hour < 12 else 'PM'} ET {et:%b} {et.day}"


def _et_day_label(ts) -> str | None:
    """A stored stamp's ET calendar day as "Dec 1". A bare YYYY-MM-DD is already a calendar
    day (the bundle cache stores a UTC date that can't be converted); an ISO stamp is
    converted from UTC. None when unparseable."""
    if isinstance(ts, str):
        try:
            d = date.fromisoformat(ts.strip())      # a bare YYYY-MM-DD only
            return f"{d:%b} {d.day}"
        except ValueError:
            pass
    lab = read_label(ts)
    if lab is None:
        return None
    return lab.split(" ET ", 1)[1]


def read_label_for(bundle) -> str | None:
    """How old a bundle's reading is, for `off_plan_buy_note`'s parentheses: "from a saved
    copy of Dec 1" when the bundle is the last-known-good copy served during a provider
    outage (`stale_as_of`), else "read 2:41 PM ET Dec 2" from `fetched_at`; None when
    neither is known."""
    if not isinstance(bundle, dict):
        return None
    stale = bundle.get("stale_as_of")
    if stale:
        day = _et_day_label(stale)
        return f"from a saved copy of {day}" if day else "from a saved copy (date unknown)"
    lab = read_label(bundle.get("fetched_at"))
    return f"read {lab}" if lab else None

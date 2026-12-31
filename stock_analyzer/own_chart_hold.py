"""Own-chart hold: a NEW buy is held while the name's OWN chart reads EXIT (owner D1 2026-12-28).

The read is `exit_advisor.classify_deterioration_tier` with NO benchmark (rel_strength 0.0), so
TRIM can never fire and EXIT is exactly the deep-drop shortcut: the drop from the 63-bar high is
at or past the ATR-scaled EXIT floor AND the price is under its 50-day average. The hold lifts
at the first price where the read is no longer EXIT (owner Q1, variant (a), "the line"):
usually where the drop falls under the floor, sometimes the 50-day average if that comes first.

Both averages and the high are read from COMPLETED daily bars only (`held_stop.completed_bars`:
bars dated before `as_of`, so today's partial bar never enters), against the price passed in.
`entry_result` is what `entry_eligibility.check_deterioration` returns. `watch_line` (D1 C6, owner D2)
is the one clause a buy carries when the read is a WATCH clear. Never import `entry_eligibility`, `entry_rr_hold`,
`budget_view` or `watchlist_advisor` here (an import cycle; the `entry_stretch` rule).

Pure, no I/O, no clock, never raises: anything that can't be measured reads "unread", and
"unread" is never "clear". Inputs are never mutated. Plain text out (no dollar sign, no bold
markers): the renderers escape at the sink.
"""
from __future__ import annotations

import math
from datetime import datetime

import pandas as pd

from stock_analyzer import constants, held_stop, indicators
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    DETERIORATION_CONFIRM_DAYS,
    DETERIORATION_EXIT_DD_CEILING,
    DETERIORATION_EXIT_DD_PCT,
    DETERIORATION_PEAK_FALLBACK_BARS,
    DETERIORATION_TREND_MA,
)
from stock_analyzer.exit_advisor import EXIT, TRIM, WATCH, _exit_floor, classify_deterioration_tier
from stock_analyzer.risk import _atr_value
from stock_analyzer.rr_readout import fmt_ratio_vs

CHECK_HOLD = "deterioration"
CHECK_UNREAD = "deterioration_unread"

_MA = DETERIORATION_TREND_MA

# Wording templates (draft; the final words get an adversarial pass before C2 wires them).
# Every number is filled from the decision: percentages one decimal, prices two.
_REASON = "own chart reads EXIT ({dd:.1f}% below its 3-month high, under its {ma}-day average); {tail}"
_REASON_NO_DD = "own chart reads EXIT (under its {ma}-day average); {tail}"
_TAIL_PRICE = "clears at or above about {p:.2f}"
_TAIL_UNREAD = "clears when its daily price history can be read"
_CLEARS_LINE = ("the price is at or above about {p:.2f}{pct}, where the drop from its 3-month high "
                "is under the {floor:.1f}% EXIT line; the level moves with each session's close")
_CLEARS_AVERAGE = ("the price is at or above about {p:.2f}{pct}, its {ma}-day average; the level "
                   "moves with each session's close")
_CLEARS_UNREAD = ("its daily price history and price can be read — re-checked every time "
                  "you open this page")
_BANNER_TITLE = "Not a buy today — its own chart reads EXIT"
_WATCH = ("its own chart is {dd:.1f}% below its 3-month high and under its {ma}-day average, "
          "short of the EXIT line that would hold it")
_YOUNG_DETAIL = ("fewer than {ma} completed sessions, so the {ma}-day own-chart check "
                 "doesn't apply")
_UNREAD_REASON = "its own chart couldn't be read ({why})"
_PASSED_ABOVE = "{dd:.1f}% below its 3-month high, at or above its {ma}-day average"
_PASSED_UNDER = "{dd}% below its 3-month high, under the {floor}% EXIT line"
_WHY_TEXT = {
    "no_history": "no daily price history",
    "no_as_of": "no as-of date",
    "no_price": "no current price",
    "no_atr": "its ATR couldn't be computed",
    "error": "the check failed",
}


def _fin(x) -> float | None:
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _pos(x) -> float | None:
    v = _fin(x)
    return v if v is not None and v > 0 else None


def _ceil_cent(x: float) -> float:
    """`x` rounded UP to the cent (float noise under a millionth of a cent is ignored)."""
    return math.ceil(round(x * 100, 6)) / 100


# ── the price-independent read ───────────────────────────────────────────────
def _unread_stats(why: str, n_bars: int = 0, as_of: str | None = None) -> dict:
    return {"state": "unread", "why": why, "sma": None, "peak": None, "peak_session": None,
            "atr": None, "below_ma_count": None, "n_bars": n_bars, "as_of": as_of}


def read(df, as_of) -> dict:
    """Price-independent stats over the COMPLETED bars before `as_of`; never raises.

    ``{"state": "ok" | "young" | "unread", "why", "sma", "peak", "peak_session", "atr",
    "below_ma_count", "n_bars", "as_of"}``, every value JSON-safe. `unread`: `df` None / not a
    frame / no High, Low or Close, zero completed bars (an empty frame can't be told from a
    failed fetch, so it fails closed), or an error (`why` ``no_history`` / ``error``); `as_of`
    None is ``no_as_of``. `young`: 1 to ``DETERIORATION_TREND_MA - 1`` completed closes (no
    50-day average exists). `ok`: `sma` is the 50-day mean of the completed closes, `peak` the
    high close of the last ``DETERIORATION_PEAK_FALLBACK_BARS`` completed bars (`peak_session`
    the ISO date of its FIRST bar), `atr` the bundle's own UNROUNDED ATR (None when it can't
    be computed), `below_ma_count` the closes among the last ``DETERIORATION_CONFIRM_DAYS``
    under their own 50-day value."""
    try:
        if as_of is None:
            return _unread_stats("no_as_of")
        if not isinstance(df, pd.DataFrame) or not {"High", "Low", "Close"} <= set(df.columns):
            return _unread_stats("no_history")
        as_of_iso = as_of.isoformat()
        bars = held_stop.completed_bars(df, as_of)
        n = len(bars)
        if n == 0:
            return _unread_stats("no_history", 0, as_of_iso)
        closes = bars["Close"].astype(float)
        if n < DETERIORATION_TREND_MA:
            return {"state": "young", "why": None, "sma": None, "peak": None,
                    "peak_session": None, "atr": None, "below_ma_count": None,
                    "n_bars": n, "as_of": as_of_iso}
        sma_series = indicators.sma(closes, DETERIORATION_TREND_MA)
        sma = float(sma_series.iloc[-1])
        window = closes.tail(DETERIORATION_PEAK_FALLBACK_BARS)
        peak = float(window.max())
        if not (math.isfinite(sma) and math.isfinite(peak)) or peak <= 0:
            return _unread_stats("error", n, as_of_iso)
        peak_session = pd.Timestamp(window.idxmax()).date().isoformat()   # first bar at the peak
        below = int((closes.tail(DETERIORATION_CONFIRM_DAYS)
                     < sma_series.tail(DETERIORATION_CONFIRM_DAYS)).sum())
        try:
            atr = _pos(_atr_value(bars))
        except Exception:
            atr = None
        return {"state": "ok", "why": None, "sma": sma, "peak": peak,
                "peak_session": peak_session, "atr": atr, "below_ma_count": below,
                "n_bars": n, "as_of": as_of_iso}
    except Exception:
        return _unread_stats("error")


# ── the decision at one price ────────────────────────────────────────────────
def _decision(state: str, why: str | None = None, stats=None, price=None, tier=None,
              dd_pct=None, exit_floor=None) -> dict:
    s = stats if isinstance(stats, dict) else {}
    return {"state": state, "tier": tier, "dd_pct": dd_pct, "exit_floor": exit_floor,
            "sma": s.get("sma"), "peak": s.get("peak"), "peak_session": s.get("peak_session"),
            "atr": s.get("atr"), "price": price, "clear_price": None, "why": why}


def _decide(stats, price) -> dict:
    """`decide` without the clear price (`clear_price` bisects over this)."""
    if not isinstance(stats, dict):
        return _decision("unread", "no_history")
    st = stats.get("state")
    if st != "ok":
        return _decision("young" if st == "young" else "unread",
                         None if st == "young" else (stats.get("why") or "no_history"), stats)
    px = _pos(price)
    if px is None:
        return _decision("unread", "no_price", stats)
    sma, peak, atr = _pos(stats.get("sma")), _pos(stats.get("peak")), _pos(stats.get("atr"))
    if sma is None or peak is None:
        return _decision("unread", "error", stats, px)
    dd = max(0.0, (peak - px) / peak * 100)
    broken = px < sma
    below = stats.get("below_ma_count")
    below = below if isinstance(below, int) and not isinstance(below, bool) else 0

    def _tier(atr_pct: float):
        return classify_deterioration_tier(
            dd_from_peak_pct=dd, atr_pct=atr_pct, trend_broken_now=broken,
            below_ma_count=below, rel_strength=0.0, price=px, avg_cost=px,
            dollar_pnl=0.0, age_days=None)

    floor = None
    unread_band = False
    if atr is not None:
        atr_pct = atr / px * 100
        floor = _exit_floor(atr_pct)
        tier = _tier(atr_pct)
    elif (not broken) or dd < DETERIORATION_EXIT_DD_PCT:
        tier = _tier(0.0)                       # floor = the base 12.0: WATCH or None at most
    elif dd >= DETERIORATION_EXIT_DD_CEILING:
        tier = EXIT                             # any ATR gives a floor at or under the ceiling
    else:
        tier = None                             # the floor can't be fixed: no hold, no clear
        unread_band = True
    live = constants.ENTRY_DETERIORATION_HOLD_TIER == EXIT
    if unread_band and live:
        return _decision("unread", "no_atr", stats, px, None, dd, None)
    # TRIM is impossible with rel_strength 0.0 (the tests pin it); if it ever came back it is
    # "clear" here, never a hold.
    state = "hold" if (live and tier == EXIT and tier != TRIM) else "clear"
    return _decision(state, None, stats, px, tier, dd, floor)


def decide(stats, price) -> dict:
    """The own-chart decision at one price; never raises.

    ``{"state": "hold" | "clear" | "unread" | "young", "tier", "dd_pct", "exit_floor", "sma",
    "peak", "peak_session", "atr", "price", "clear_price", "why"}``. `hold` when the tier is
    EXIT (and `ENTRY_DETERIORATION_HOLD_TIER` is "EXIT"); WATCH / None is `clear` (D2); a stats
    state of young / unread passes through; a price that is not finite and positive is
    ``unread`` / ``no_price``. With the ATR unknown: price at or above the 50-day average, or a
    drop under ``DETERIORATION_EXIT_DD_PCT``, reads as clear; a drop at or past
    ``DETERIORATION_EXIT_DD_CEILING`` under the average is EXIT; in between it is ``unread`` /
    ``no_atr``. `clear_price` is filled for a hold only."""
    try:
        d = _decide(stats, price)
        if d["state"] == "hold":
            d["clear_price"] = clear_price(stats, price)
        return d
    except Exception:
        return _decision("unread", "error")


def clear_price(stats, price) -> float | None:
    """For a hold: the lowest whole-cent price above `price` at which the read stops being a
    hold, with the 50-day average, high and ATR frozen at today's completed-bar values (None
    for anything that is not a hold, and None when the ATR is unknown: the band can't be
    stated). Bisection over whole cents between the price and the cent above the 50-day average
    (a hold needs the price under it, so that cent is never a hold), not a cent scan; the
    result is always a cent that is not a hold whose cent below (at or above `price`) is one."""
    try:
        d = _decide(stats, price)
        if d["state"] != "hold" or d["atr"] is None:
            return None
        k_lo = math.floor(float(price) * 100)                 # a hold: at or under `price` (no round-up past it)
        k_hi = math.ceil(round(float(d["sma"]) * 100, 6))
        for _ in range(5):                                    # float noise at the average itself
            if _decide(stats, k_hi / 100)["state"] != "hold":
                break
            k_hi += 1
        else:
            return None
        if k_hi <= k_lo:
            return None
        while k_hi - k_lo > 1:
            mid = (k_lo + k_hi) // 2
            if _decide(stats, mid / 100)["state"] == "hold":
                k_lo = mid
            else:
                k_hi = mid
        return round(k_hi / 100, 2)
    except Exception:
        return None


def watch_line(decision, ticker=None) -> str | None:
    """The D2 clause for a buy whose own chart reads WATCH (D1 C6): plain lower-case text with no
    full stop, folded into the buy's own reason by the caller (escape it at the sink). Returned only
    when the hold is live (`ENTRY_DETERIORATION_HOLD_TIER` is "EXIT"), the decision is a `clear`
    whose tier is WATCH, the drop is finite and the price is finite, positive and under a finite,
    positive 50-day average (the clause says so, so it checks that itself). None for a hold, unread,
    young, a tier of None, a retired hold (no line "would hold it") or anything that is not a
    decision dict; never raises. It prints no number for the EXIT line: the line moves with the
    price (ATR%), and with the ATR unknown it is only known to be at least the base floor.
    `ticker` is accepted and unused (the `hold_text` symmetry): the card names the ticker."""
    try:
        if constants.ENTRY_DETERIORATION_HOLD_TIER != EXIT:
            return None
        if not isinstance(decision, dict):
            return None
        if decision.get("state") != "clear" or decision.get("tier") != WATCH:
            return None
        dd = _fin(decision.get("dd_pct"))
        px, sma = _pos(decision.get("price")), _pos(decision.get("sma"))
        if dd is None or px is None or sma is None or not px < sma:
            return None
        # floored to the tenth, so the drop never prints equal to a line it is under (11.96 under a
        # 12.0 line reads 11.9, not 12.0; a WATCH drop is at least 6.0, so the floor stays positive)
        return _WATCH.format(dd=math.floor(round(dd * 10, 6)) / 10, ma=_MA)
    except Exception:
        return None


# ── wording ──────────────────────────────────────────────────────────────────
def hold_text(decision, ticker=None) -> dict:
    """``{"reason", "clears_when", "banner_title", "banner_body"}`` for a hold decision; never
    raises. The `reason` ENDS with the clearing clause (Home relays the reason only);
    `banner_body` is the reason alone (the Analysis banner appends `clears_when` itself).
    `ticker` is accepted for the caller's wording pass and unused: the wording names no ticker (the
    card around it does). Every number comes from `decision`."""
    try:
        d = decision if isinstance(decision, dict) else {}
        dd, px = _fin(d.get("dd_pct")), _pos(d.get("price"))
        p_star, sma = _pos(d.get("clear_price")), _pos(d.get("sma"))
        atr = _pos(d.get("atr"))
        tail = _TAIL_PRICE.format(p=p_star) if p_star is not None else _TAIL_UNREAD
        reason = (_REASON.format(dd=dd, ma=_MA, tail=tail) if dd is not None
                  else _REASON_NO_DD.format(ma=_MA, tail=tail))
        if p_star is None:
            clears = _CLEARS_UNREAD
        else:
            pct = f" (+{(p_star / px - 1) * 100:.1f}%)" if px is not None else ""
            # the average clears it first when the clear price is at or above the average the
            # decision itself carries (the same `price < sma` test `decide` holds on), never a
            # float equality against a recomputed ceiling
            if sma is not None and p_star >= sma:
                clears = _CLEARS_AVERAGE.format(p=p_star, pct=pct, ma=_MA)
            else:
                # the EXIT line AT THE CLEAR PRICE (the ATR sets it, so it is lower than today's
                # when the price rises); the ceiling when the ATR is unknown
                floor = (_exit_floor(atr / p_star * 100) if atr is not None
                         else DETERIORATION_EXIT_DD_CEILING)
                clears = _CLEARS_LINE.format(p=p_star, pct=pct, floor=floor)
        return {"reason": reason, "clears_when": clears, "banner_title": _BANNER_TITLE,
                "banner_body": reason}
    except Exception:
        reason = _REASON_NO_DD.format(ma=_MA, tail=_TAIL_UNREAD)
        return {"reason": reason, "clears_when": _CLEARS_UNREAD, "banner_title": _BANNER_TITLE,
                "banner_body": reason}


# ── the entry check ──────────────────────────────────────────────────────────
def _unread_hold(why: str | None) -> dict:
    return {"kind": "hold", "check": CHECK_UNREAD, "gate_id": None,
            "reason": _UNREAD_REASON.format(why=_WHY_TEXT.get(why, _WHY_TEXT["error"])),
            "clears_when": _CLEARS_UNREAD, "gate_value": None, "gate_threshold": None}


def stats_json(stats) -> dict | None:
    """`read`'s output with every value as plain JSON (dates / timestamps to ISO strings, numpy
    numbers to Python ones, NaN / inf to None), so a candidate dict that carries it is
    `json.dumps`-able. `result_from` / `decide` give the SAME answer on this form as on the raw
    stats (D1 C3: one read, carried on the candidate to every surface). None / a non-dict stays
    None; never raises."""
    if not isinstance(stats, dict):
        return None

    def _j(v):
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, datetime):
            # a timestamp is a day here (`read` emits ISO dates, `as_of` / `peak_session`): date only
            try:
                return v.date().isoformat()
            except Exception:
                return None
        if hasattr(v, "isoformat"):
            try:
                return v.isoformat()
            except Exception:
                return None
        if isinstance(v, int):
            return int(v)
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(f):
            return None
        return int(f) if hasattr(v, "dtype") and getattr(v.dtype, "kind", "") in "iu" else f

    try:
        return {str(k): _j(v) for k, v in stats.items()}
    except Exception:
        return None


def result_from(stats, price, asset_type=None) -> dict | None:
    """The own-chart entry check from an already-read `stats` (`read` / `stats_json` output) and a
    price; never raises. The tail of `entry_result` (same shapes: young ``passed`` note, unread
    ``hold``, ``deterioration`` ``hold``, otherwise ``passed``), so Grow Today and the intraday
    re-decision, which carry one `chart_read` per candidate, get the SAME answer as the Watchlist.
    None when the hold is retired (`ENTRY_DETERIORATION_HOLD_TIER` is None). `stats` None or not
    a dict is ``unread`` / ``no_history``, never a pass. `asset_type` ``"etf"`` marks a fund's
    hold (`asset` "etf", `same_check` None)."""
    try:
        if constants.ENTRY_DETERIORATION_HOLD_TIER is None:
            return None
        if not isinstance(stats, dict):
            return _unread_hold("no_history")
        if stats.get("state") == "young":
            return {"kind": "passed", "check": CHECK_HOLD, "young": True,
                    "detail": _YOUNG_DETAIL.format(ma=DETERIORATION_TREND_MA)}
        if stats.get("state") != "ok":
            return _unread_hold(stats.get("why"))
        d = decide(stats, price)
        if d["state"] in ("unread", "young"):
            return _unread_hold(d["why"])
        if d["state"] == "hold":
            t = hold_text(d, None)
            h = {"kind": "hold", "check": CHECK_HOLD, "gate_id": None,
                 "reason": t["reason"], "clears_when": t["clears_when"],
                 "gate_value": d["dd_pct"], "gate_threshold": d["exit_floor"],
                 "clear_price": d["clear_price"], "banner_title": t["banner_title"],
                 "banner_body": t["banner_body"], "asset": "stock"}
            if asset_type == ASSET_TYPE_ETF:
                h["asset"] = "etf"
                h["same_check"] = None
            return h
        if d["sma"] is not None and d["price"] >= d["sma"]:
            detail = _PASSED_ABOVE.format(dd=d["dd_pct"], ma=_MA)
        else:
            floor = d["exit_floor"] if d["exit_floor"] is not None else DETERIORATION_EXIT_DD_PCT
            # the drop never prints equal to (or past) the line it is under: 11.96 vs 12.0 reads "11.96"
            ft = f"{floor:.1f}"
            dd_txt = fmt_ratio_vs(d["dd_pct"], floor, round(floor, 1))
            if dd_txt == ft:
                # an ATR-scaled line can still print equal to the drop under it (12.33 vs 12.346 both
                # read 12.3): show the drop floored and the line ceiled to the cent
                dd_txt = f"{math.floor(round(d['dd_pct'] * 100, 6)) / 100:.2f}"
                ft = f"{math.ceil(round(floor * 100, 6)) / 100:.2f}"
            detail = _PASSED_UNDER.format(dd=dd_txt, floor=ft)
        note = {"kind": "passed", "check": CHECK_HOLD, "detail": detail}
        w = watch_line(d)
        if w is not None:
            note["watch"] = w                    # D2: the buy's own reason carries it (D1 C6)
        return note
    except Exception:
        return _unread_hold("error")


def entry_result(bundle, as_of) -> dict | None:
    """The own-chart entry check for one name; never raises. None when the hold is retired
    (`ENTRY_DETERIORATION_HOLD_TIER` is None) or `as_of` is None (not wired). Otherwise
    `result_from` over `read(bundle df, as_of)` at the bundle's `current_price`, one of:

    * young (fewer than 50 completed sessions): a ``passed`` note with ``young`` True;
    * unread: a ``hold`` ``deterioration_unread`` (an abstention: no gate id, no ledger row);
    * a ``hold`` ``deterioration`` when the read is EXIT, with `gate_value` (the drop),
      `gate_threshold` (the EXIT floor), `clear_price`, the `hold_text` fields and `asset`
      ("etf" / "stock"); `gate_id` is None here (the caller fills it, the G-40 pattern); a
      fund's hold carries ``same_check`` None, the `entry_stretch` precedent;
    * otherwise a ``passed`` note stating the measured fact (plus ``watch``, the `watch_line`
      clause, when the read is a WATCH clear)."""
    try:
        if constants.ENTRY_DETERIORATION_HOLD_TIER is None or as_of is None:
            return None
        b = bundle if isinstance(bundle, dict) else None
        stats = read(None if b is None else b.get("df"), as_of)
        return result_from(stats, None if b is None else b.get("current_price"),
                           None if b is None else b.get("asset_type"))
    except Exception:
        return _unread_hold("error")

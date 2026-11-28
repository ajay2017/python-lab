"""Gate module: what today's Act Today call already does about the sector Hard Cap card
(brief-consolidation C1b, docs/plans/brief-consolidation-spec.md section 1b).

The sector Hard Cap card (`risk` kind, rec_type `sector_concentration`) is its own Act
Today card (C1): its ticker is only an attribution (the sector's largest holding), so it
sits beside a same-name stop breach / Sell instead of being dropped by it. That leaves
two cards that can both sell the same shares. This module reads the post-demotion Act
view's sell cover (`act_sell_cover.view_sell_cover`) against the sector's member holdings
and returns the one line the card shows and, when a member is sold WHOLE, the trim target
net of it (owner Q2: net full exits only; a partial seller is named, never netted).

  decide(flag, cover) -> {"exited", "also_selling", "netted", "covered", "candidates",
                          "net_target_dollar", "net_target_pp", "post_pct", "held_back",
                          "redeploy_line", "line"}

`exited` / `also_selling` are upper-cased member tickers (exit True / any other sell).

The card's trim is sized on a CASH basis (`sector_trim_size`, SectorTrimCashDenom): X is
what must be sold so the sector is at or under SECTOR_ELEVATED after the sale even if the
proceeds are NOT redeployed. The flag carries the sector's market value `sector_value`,
the denominator `trim_target_denom` and the basis `trim_basis`; X is recomputed from them
(unrounded). Netting happens only when X is known (a flag without `sector_value` /
`trim_basis`, e.g. a legacy memoized one, or an unusable denominator, is NOT netted) and
EVERY exited member has a finite market value > 0: then `net = max(0, X - sum of exited
values)` (exact on both bases, because X(S - Ev, d - Ev) = X - Ev), `net_target_dollar`
= ceil(net), `covered = (net == 0)` (the exits alone bring the sector to SECTOR_ELEVATED
even kept as cash, so covered <=> post_pct <= SECTOR_ELEVATED), and `candidates` drops
the exited names (they are already being sold in full). Otherwise `netted` is False and
`net_target_*` / `candidates` equal the flag's own (the plan is unchanged, the line says
it was sized before the sale). `cover` None (the Act Today view could not be built), a
missing flag, or no sold name -> no line, plan unchanged: a sale that couldn't be read
never shrinks a trim.

Owner U2 (2026-11-28): when today's Act Today view also sells a name OUTSIDE the sector,
kept as cash that sale raises the sector's share of what stays invested, so the line
adds a re-check line (never netted; a shorter wording when the card is covered so it does
not contradict "no other trim is needed").

Members come from `flag["sector_members"]`; a legacy memoized flag without it falls back
to `trim_candidates` + `trim_excluded_recent`. Pure (no streamlit, no I/O; inputs are
never mutated). `post_pct` = the sector's weight (percent of what stays invested) after
the exits with the proceeds kept as cash (None when not netted); `held_back` = the flag's
`trim_excluded_recent` minus the exited names. `redeploy_line` = the optional Redeploy
caption (the trim already reaches SECTOR_ELEVATED kept as cash; the figure if all of it
went into other sectors), None when the basis is unknown. No `$`, `**` or share count in
`line` (🙈 Hide values masks shares).
"""
from __future__ import annotations

import math
import numbers

from stock_analyzer import act_sell_cover, sector_trim_size
from stock_analyzer.constants import SECTOR_ELEVATED

# The only `trim_basis` values risk_advisor writes: the equity basis (the sale also
# leaves the denominator) and the dormant net-capital basis (it does not).
_BASIS_SHRINKS = {"cash_equity": True, "cash_net_capital": False}

# Float hygiene, not a decision threshold: the exited members' values are summed in ticker
# order and the sector's value in book order, so a full-sector exit can differ from S by a
# few ulps. A relative gap this small is rounding; a real excess still fails safe.
_FLOAT_REL_TOL = 1e-9


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _finite(v) -> float | None:
    """A finite float, or None (bool, str, NaN, inf, None)."""
    if isinstance(v, bool) or not isinstance(v, numbers.Real):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _list(v) -> list:
    """`v` when it is a list, else [] (a missing / malformed key is just empty)."""
    return list(v) if isinstance(v, list) else []


def _members(flag: dict) -> list[dict]:
    """Every member holding as {"ticker" (upper), "market_value"}, deduped, in order."""
    raw = flag.get("sector_members")
    if not isinstance(raw, list):
        raw = _list(flag.get("trim_candidates")) + _list(flag.get("trim_excluded_recent"))
    out: list[dict] = []
    seen: set[str] = set()
    for m in raw:
        if not isinstance(m, dict):
            continue
        t = _norm(m.get("ticker"))
        if not t or t in seen:
            continue
        seen.add(t)
        out.append({"ticker": t, "market_value": m.get("market_value")})
    return out


def _names(ts: list[str]) -> str:
    """"A", "A and B", "A, B and C"."""
    if len(ts) <= 1:
        return "".join(ts)
    return ", ".join(ts[:-1]) + " and " + ts[-1]


def _pp(net: float, denom) -> float | None:
    d = _finite(denom)
    if d is None or d <= 0:
        return None
    return net / d * 100.0


def _cash_size(f: dict):
    """(S, d, shrinks, X) from the flag's sector_value / trim_target_denom / trim_basis,
    or None when the flag was not sized on a known cash basis (legacy / unusable)."""
    shrinks = _BASIS_SHRINKS.get(f.get("trim_basis"))
    s_val = _finite(f.get("sector_value"))
    d = _finite(f.get("trim_target_denom"))
    if shrinks is None or s_val is None or d is None:
        return None
    x = sector_trim_size.cash_trim_dollars(s_val, d, SECTOR_ELEVATED, denom_shrinks=shrinks)
    if x is None:
        return None
    return s_val, d, shrinks, x


def _redeploy_line(sector: str, size, covered: bool = False) -> str | None:
    """The optional Redeploy caption (owner U1); None when the basis is unknown. When the
    card is covered the sales (not a trim shown above) already reach the warn level."""
    if size is None:
        return None
    s_val, d, _shrinks, x = size
    if covered:
        txt = (f"Optional. Today's Act Today sales already bring {sector} to "
               f"{SECTOR_ELEVATED:.0f}% if you keep the cash.")
    else:
        txt = (f"Optional. The trim above already brings {sector} to {SECTOR_ELEVATED:.0f}% if "
               "you keep the cash.")
    y = sector_trim_size.redeployed_pct(s_val, d, x)
    if y is not None:
        txt += (f" Putting all of it into other sectors would take {sector} to about "
                f"{y:.1f}%.")
    return txt


def decide(flag, cover) -> dict:
    """See the module doc. `flag` = the sector card's `sector_concentration` risk flag;
    `cover` = `act_sell_cover.view_sell_cover(act_view)` (None = view offline)."""
    f = flag if isinstance(flag, dict) else {}
    cands = _list(f.get("trim_candidates"))
    sector = str(f.get("sector") or "").strip() or "sector"
    size = _cash_size(f) if f else None
    out = {
        "exited": [], "also_selling": [], "netted": False, "covered": False,
        "candidates": cands,
        "net_target_dollar": f.get("trim_target_dollar"),
        "net_target_pp": f.get("trim_target_pp"),
        "post_pct": None,
        "held_back": _list(f.get("trim_excluded_recent")),
        "redeploy_line": _redeploy_line(sector, size) if f else None,
        "line": None,
    }
    if not f or not isinstance(cover, dict):
        return out

    members = _members(f)
    member_set = {m["ticker"] for m in members}
    exited: list[dict] = []
    also: list[str] = []
    for m in members:
        entry = act_sell_cover.cover_for(cover, m["ticker"])
        if entry is None:
            continue
        if entry.get("exit") is True:
            exited.append(m)
        else:
            also.append(m["ticker"])
    # U2: Act Today also sells a name outside the sector (only meaningful when the
    # members are known).
    outside = bool(member_set) and any(
        _norm(k) and _norm(k) not in member_set for k in cover)
    out["exited"] = [m["ticker"] for m in exited]
    out["also_selling"] = also
    # A same-day buy that Act Today exits in full is not "held back to settle".
    out["held_back"] = [r for r in out["held_back"]
                        if not (isinstance(r, dict)
                                and _norm(r.get("ticker")) in set(out["exited"]))]
    if not exited and not also and not outside:
        return out

    ex_names = out["exited"]
    parts: list[str] = []

    if exited:
        values = [_finite(m["market_value"]) for m in exited]
        if size is not None and all(v is not None and v > 0 for v in values):
            s_val, d, shrinks, x = size
            ev = sum(values)
            if s_val < ev <= s_val + _FLOAT_REL_TOL * max(1.0, s_val):
                ev = s_val                       # rounding on a full-sector exit, not a real excess
            post = sector_trim_size.post_sale_pct(s_val, d, ev, denom_shrinks=shrinks)
            if post is not None:
                # Linear on both bases: X(S - Ev, d - Ev) = X - Ev.
                net = max(0.0, x - ev)
                if net <= _FLOAT_REL_TOL * max(1.0, x):
                    net = 0.0                    # a ~1e-12 remainder must not read as "$1 left"
                out["netted"] = True
                out["covered"] = net == 0
                out["net_target_dollar"] = math.ceil(net)
                out["net_target_pp"] = _pp(net, d)
                out["post_pct"] = post
                out["redeploy_line"] = _redeploy_line(sector, size, covered=net == 0)
                drop = set(ex_names)
                out["candidates"] = [c for c in cands
                                     if not (isinstance(c, dict)
                                             and _norm(c.get("ticker")) in drop)]
        if out["covered"]:
            parts.append(
                f"🏠 Today's Act Today call already sells all of {_names(ex_names)}, which by "
                f"itself brings {sector} down to the {SECTOR_ELEVATED:.0f}% level even if the "
                f"proceeds stay as cash. No other {sector} trim is needed today.")
        elif out["netted"]:
            parts.append(
                f"🏠 Today's Act Today call already sells all of {_names(ex_names)} ({sector}). "
                "That sale counts toward this sector trim; the 🔎 Rebalance plan below sizes "
                "only the rest.")
        else:
            parts.append(
                f"🏠 Today's Act Today call already sells all of {_names(ex_names)} ({sector}). "
                "The 🔎 Rebalance plan below was sized before that sale; re-check it once the "
                "sale is logged.")

    if also:
        one = len(also) == 1
        sent = (f"{_names(also)} also {'has' if one else 'have'} "
                f"{'its' if one else 'their'} own sell in today's Act Today call; the "
                f"🔎 Rebalance plan was sized before {'that sale' if one else 'those sales'} "
                f"and shrinks once {'it is' if one else 'they are'} logged; for "
                f"{'that name' if one else 'those names'}, sell the larger of the two "
                "amounts, not the two added together.")
        parts.append(sent if parts else "🏠 " + sent)

    if outside:
        if out["covered"]:
            sent = (f"Today's other Act Today sales outside {sector}, kept as cash, raise "
                    f"{sector}'s share again; re-check once they're logged.")
        else:
            sent = (f"This trim was sized before today's other Act Today sales outside "
                    f"{sector}; kept as cash they raise {sector}'s share, so re-check once "
                    "they're logged.")
        parts.append(sent if parts else "🏠 " + sent)

    out["line"] = " ".join(parts)
    return out

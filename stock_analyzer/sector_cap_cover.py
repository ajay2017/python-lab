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

`surface` ("home" default, "risk_analysis") only changes the wording of the sentences that
point at the plan: Home says "the 🔎 Rebalance plan below"; 🔗 Risk Analysis, which has no
such plan, says "the trim on this card" (`risk_analysis_line`).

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

from stock_analyzer import act_sell_cover, act_sell_mention, sector_trim_size
from stock_analyzer.constants import DIVERSIFY_DISPLAY_TOP, SECTOR_ELEVATED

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


def decide(flag, cover, surface: str = "home") -> dict:
    """See the module doc. `flag` = the sector card's `sector_concentration` risk flag;
    `cover` = `act_sell_cover.view_sell_cover(act_view)` (None = view offline).
    `surface` only picks the wording of the "plan was sized before the sale" sentences:
    "home" (default) points at the 🔎 Rebalance plan below the card; "risk_analysis" (the
    🔗 Risk Analysis card, which has no such plan) points at the trim on the card itself.
    Nothing but `line` depends on it; an unknown surface reads as "home"."""
    ra = surface == "risk_analysis"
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
                + ("That sale counts toward this sector trim, but the trim on this card was "
                   "sized before it: subtract it, or re-check once the sale is logged." if ra else
                   "That sale counts toward this sector trim; the 🔎 Rebalance plan below sizes "
                   "only the rest."))
        else:
            parts.append(
                f"🏠 Today's Act Today call already sells all of {_names(ex_names)} ({sector}). "
                + ("The trim on this card was sized before that sale; re-check it once the "
                   "sale is logged." if ra else
                   "The 🔎 Rebalance plan below was sized before that sale; re-check it once the "
                   "sale is logged."))

    if also:
        one = len(also) == 1
        if ra:
            # The Risk Analysis card shows only the sector total, no per-name amount, so it
            # must not tell the reader to "sell the larger of the two amounts".
            sent = (f"{_names(also)} also {'has its own sell' if one else 'have their own sells'} "
                    f"in today's Act Today call; "
                    f"{'that sale counts' if one else 'those sales count'} toward this sector "
                    f"trim, which was sized before {'it' if one else 'them'}, so re-check the "
                    f"trim once {'the sale is' if one else 'the sales are'} logged rather than "
                    f"adding {'the two' if one else 'them'} together.")
        else:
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


def risk_analysis_line(rec, cover) -> dict:
    """The 🔗 Risk Analysis Risk Action Plan's sector Hard Cap card note (B1 C6,
    RaSectorCapCoverParity): the same decision 🏠 Home's card renders. `rec` is the raw
    risk_advisor `sector_concentration` rec (it carries every field the Brief copies onto
    its flag, so `decide` reads it as-is); `cover` = the verified Act Today sell cover
    (`stale_withhold.risk_sector_card`'s "cover", `act_sell_cover.view_sell_cover` of the
    verified read's view), None = couldn't check.

      {"state": "unverified", "text": caption}  cover None: the sales weren't checked
      {"state": "line",       "text": decide's line}
      {"state": "none",       "text": None}     checked, nothing to say

    Plain text (st.caption); the cover None never reads as "nothing sold"."""
    r = rec if isinstance(rec, dict) else {}
    if cover is None:
        sector = str(r.get("sector") or "").strip()
        return {"state": "unverified",
                "text": act_sell_mention.unverified_caption("risk_sector", sector)}
    line = decide(r, cover, surface="risk_analysis")["line"]
    if line:
        return {"state": "line", "text": line}
    return {"state": "none", "text": None}


def plan_rows(flag, cover) -> dict:
    """The names 🏠 Home's 🔎 Rebalance plan renders as the sector trim (HealthOtherDimensionCopy),
    by the same rule the card uses (`decide` first, then the plan block in app.py):

      covered (today's full exits already bring the sector to `SECTOR_ELEVATED` kept as cash)
                      -> no trim block, names []
      a net target in dollars and an allocation with rows
                      -> the tickers of `portfolio.trim_allocation(candidates, net_target_dollar,
                         trim_target_denom)` (greedy, lowest score first, stops at the target),
                         `sized` True
      otherwise (no target, e.g. a legacy flag, or an allocation with no row)
                      -> the first `DIVERSIFY_DISPLAY_TOP` candidates, `sized` False
      no candidates   -> names []

    Returns {"names": [TICKER, ...], "sized": bool, "readable": bool, "members": [TICKER, ...] | None}.
    `readable` False = the flag or cover can't be read (not dicts, `trim_candidates` not a list of
    dicts, or any error): names [], so the caller states "no decision" instead of silence.
    `members` = every holding of the sector (`sector_members`, else the legacy fallback),
    upper-cased, for a caller that must name only the holdings the plan could concern; None when
    the flag carries no readable member list. Pure; never raises."""
    out = {"names": [], "sized": False, "readable": False, "members": None}
    try:
        if not isinstance(flag, dict) or not isinstance(cover, dict):
            return out
        raw = flag.get("trim_candidates")
        if not isinstance(raw, list) or any(not isinstance(c, dict) for c in raw):
            if isinstance(flag.get("sector_members"), list):      # still names the sector's holdings
                out["members"] = [m["ticker"] for m in _members(flag)]
            return out
        d = decide(flag, cover)
        out["members"] = [m["ticker"] for m in _members(flag)]
        out["readable"] = True
        if d["covered"]:
            return out
        cands = [c for c in (d["candidates"] or []) if isinstance(c, dict)]
        if not cands:
            return out
        rows: list = []
        if d["net_target_dollar"]:
            from stock_analyzer.portfolio import trim_allocation     # lazy: portfolio is heavy
            alloc = trim_allocation(cands, d["net_target_dollar"], flag.get("trim_target_denom"))
            got = alloc.get("rows")
            rows = got if isinstance(got, list) else []
        picked = ([r.get("ticker") for r in rows] if rows
                  else [c.get("ticker") for c in cands[:DIVERSIFY_DISPLAY_TOP]])
        names: list = []
        for t in picked:
            n = _norm(t)
            if n and n not in names:
                names.append(n)
        out["names"] = names
        out["sized"] = bool(rows)
        return out
    except Exception:
        return {"names": [], "sized": False, "readable": False, "members": None}

"""
The sector "no trim" decision, worded once (RiskAdvisorElevatedVsRoom, owner 2026-12-25;
docs/plans/risk-advisor-elevated-vs-room.md).

Between `SECTOR_CEILING` and `SECTOR_TRIM_TRIGGER` the app's decision for a sector is
"new buys are held, nothing is trimmed"; under the cap it is "no trim". This module words
that decision for the surfaces that state it and decides which of them may state it:

  - `is_no_trim(rec)`: a Risk Advisor sector rec that is one of the two no-trim cards
    (the OK "No Sector Trim" card or the MEDIUM "Buys Held, No Trim" card).
  - `card_line(rec, read, unpriced)`: the 🔗 Risk Analysis line for such a card, or a
    withheld "No {sector} trim decision: ..." line when the verified Act Today read isn't
    current or a holding couldn't be priced (a failed read is never an all-clear).
  - `journal_lines(cc, ticker, sector, port_df)`: the 📒 Trade Journal's entry-time lines
    (single name and sector) for a logged BUY.
  - `health_line(detail)`: the 🏆 Portfolio Health concentration action line.

Pure. Plain text with `**bold**` only in `journal_lines` (the app renders those as
markdown); the app escapes `health_line` and `card_line` text at the HTML sink. The bands
come from `concentration_band`; every threshold from `constants`.
"""
from __future__ import annotations

from stock_analyzer import concentration_band as _band
from stock_analyzer import stale_withhold
from stock_analyzer.buy_check_state import UNPRICED_ALL
from stock_analyzer.constants import (
    SECTOR_CEILING,
    SECTOR_ELEVATED,
    SECTOR_TRIM_TRIGGER,
    SINGLE_NAME_CEILING,
    SINGLE_NAME_TRIM_TRIGGER,
    UNCLASSIFIED_SECTOR,
)

_NO_TRIM_PAIRS = frozenset({("OK", _band.UNDER), ("MEDIUM", _band.AT_CAP)})


def _join_and(names) -> str:
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def is_no_trim(rec) -> bool:
    """True for a `sector_concentration` rec that is the OK ("No Sector Trim") or MEDIUM
    ("Buys Held, No Trim") card: (priority, sector_band) in {(OK, under_cap), (MEDIUM, at_cap)}."""
    try:
        return (isinstance(rec, dict)
                and rec.get("type") == "sector_concentration"
                and (rec.get("priority"), rec.get("sector_band")) in _NO_TRIM_PAIRS)
    except Exception:
        return False


def _withheld(text, refresh=False) -> dict:
    return {"withheld": True, "cover": None, "text": text, "refresh": refresh}


def card_line(rec, read, unpriced) -> dict:
    """{"withheld", "cover", "text", "refresh"} for a no-trim sector card.

    `read`: the verified Act Today read (`app._verified_act_today_read()`); `unpriced`:
    `buy_check_state.unpriced_holdings(...)` ({TICKER: sector | UNPRICED_ALL}, `{}` = none,
    None = couldn't be checked). In order:
      1. not a no-trim rec, or no sector -> withheld, the offline wording;
      2. the Risk Analysis sector card's own read check (`stale_withhold.risk_sector_card`:
         CHANGED / UNREAD / OFFLINE) -> withheld with its text and refresh flag;
      3. `unpriced` None -> withheld ("couldn't check whether every holding was priced");
      4. an unpriced holding in this sector, or one whose sector is unknown
         (`UNPRICED_ALL`) -> withheld, naming it (no refresh: pricing isn't a Home refresh);
      5. otherwise the rec's own `recommendation`; a missing / non-str one is withheld as 1.
    Never raises.
    """
    try:
        sector = rec.get("sector") if isinstance(rec, dict) else None
        s = str(sector).strip() if sector is not None else ""
        off = _withheld(stale_withhold.text("offline", noun="sector trim"))
        if not is_no_trim(rec) or not s:
            return off
        rs = stale_withhold.risk_sector_card(read, s)
        if rs.get("withheld"):
            return _withheld(rs.get("text"), bool(rs.get("refresh")))
        if not isinstance(unpriced, dict):
            return _withheld(f"No {s} trim decision: the app couldn't check whether every "
                             "holding was priced.")
        names = sorted(str(tk) for tk, sec in unpriced.items()
                       if sec == UNPRICED_ALL or sec == s)
        if names:
            return _withheld(f"No {s} trim decision: {_join_and(names)} couldn't be priced, "
                             f"so {s}'s real weight may be higher than shown.")
        text = rec.get("recommendation")
        if not isinstance(text, str) or not text:
            return off
        return {"withheld": False, "cover": None, "text": text, "refresh": False}
    except Exception:
        return _withheld(stale_withhold.text("offline", noun="sector trim"))


def _is_largest(raw_post, port_df, post_total, s):
    """True / False / None (unknown): is `raw_post` at least every OTHER real sector's share
    of the post-trade book? None when the frame or total can't be read."""
    try:
        if post_total is None:
            return None
        others = _band.raw_sector_pcts(port_df, denom=post_total)
        if others is None:
            return None
        top = max([v for k, v in others.items() if k != s] or [0.0])
        return float(raw_post) >= top
    except Exception:
        return None


def journal_lines(cc, ticker, sector, port_df) -> dict:
    """{"name": str | None, "sector": str | None}: the Trade Journal's entry-time lines for
    a BUY, from `concentration.assess_add_concentration`'s result `cc` (None for a missing
    one). `name` when `cc["name_breach"]`, `sector` when `cc["sector_hard"]`. `**bold**` is
    for the app's markdown. Never raises."""
    out = {"name": None, "sector": None}
    try:
        if not isinstance(cc, dict):
            return out
        c, t, e = SECTOR_CEILING, SECTOR_TRIM_TRIGGER, SECTOR_ELEVATED
        n15, n18 = SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER
        if cc.get("name_breach"):
            w = cc.get("post_name_wt")
            nb = _band.name_band(w)
            if nb == _band.TRIM:
                out["name"] = (f"**{ticker}** is now ~**{float(w):.1f}%** of your book, over the "
                               f"{n18:.0f}% single-name trim trigger: adds to it are held, and "
                               f"🏠 Act Today states today's trim of it back to {n15:.0f}%.")
            elif nb == _band.AT_CAP:
                out["name"] = (f"**{ticker}** is now ~**{float(w):.1f}%** of your book, at or "
                               f"above the {n15:.0f}% single-name cap: adds to it are held, and "
                               f"no trim is made at or below {n18:.0f}%.")
        if cc.get("sector_hard"):
            raw_post = cc.get("post_sector_wt_raw")
            s = str(sector).strip() if sector is not None else ""
            p = _band.pct_text(raw_post)
            if not s or s == UNCLASSIFIED_SECTOR:
                disp = s or UNCLASSIFIED_SECTOR
                out["sector"] = (f"**{disp}** (no sector yet) is now ~**{p}%**: it is outside "
                                 f"the {c:.0f}% sector cap, so no sector trim is made for it.")
            elif _band.sector_band(raw_post) != _band.TRIM:
                out["sector"] = (f"Sector **{s}** is now ~**{p}%**, at or above your {c:.0f}% "
                                 f"sector cap: new buys in it are held. No trim below {t:.0f}%.")
            else:
                largest = _is_largest(raw_post, port_df, cc.get("post_total"), s)
                if largest is True:
                    out["sector"] = (f"Sector **{s}** is now ~**{p}%**, at or above the "
                                     f"{t:.0f}% sector trim trigger: new buys in it are held, "
                                     f"and 🏠 Act Today states today's trim of it back to "
                                     f"{e:.0f}% of what stays invested.")
                elif largest is False:
                    out["sector"] = (f"Sector **{s}** is now ~**{p}%**, at or above your "
                                     f"{c:.0f}% sector cap: new buys in it are held. No trim: "
                                     "🏠 Act Today sizes a sector trim only for your largest "
                                     "sector.")
                else:
                    out["sector"] = (f"Sector **{s}** is now ~**{p}%**, at or above the "
                                     f"{t:.0f}% sector trim trigger: new buys in it are held; "
                                     "🏠 Act Today decides the trim on Home's next build.")
        return out
    except Exception:
        return {"name": None, "sector": None}


_UNREADABLE = "No concentration decision here: the sector or single-name weight couldn't be read."


def _no_real_sector_line(d, nb) -> str:
    """HealthUnreadableAllOther: no holding has a real sector (every one is unclassified), which
    `concentration_band.raw_sector_pcts` reads as {} (checked) and not None (unreadable). The
    sector cap has nothing to measure, so no sector trim or hold is made; the single-name band
    still decides. `d["sector_no_real"]` is True and `nb` is a readable name band."""
    c = SECTOR_CEILING
    n15, n18 = SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER
    n = d.get("worst_name")
    w = float(d.get("max_name_wt"))
    if nb == _band.TRIM:
        name = (f"{n} is {w:.1f}% of your book, over the {n18:.0f}% single-name trim "
                f"trigger: adds to it are held, and 🏠 Act Today states today's trim of "
                f"it back to {n15:.0f}%.")
    elif nb == _band.AT_CAP:
        name = (f"{n} is {w:.1f}% of your book, at or above the {n15:.0f}% single-name "
                f"cap: adds to it are held, and no trim is made at or below {n18:.0f}%.")
    else:
        return (f"No sector or single-name trim or hold: none of your holdings has a sector "
                f"set yet, so the {c:.0f}% sector cap has nothing to measure, and your largest "
                f"name ({n}, {w:.1f}%) is under the {n15:.0f}% single-name cap.")
    return (f"{name} No sector trim or hold: none of your holdings has a sector set yet, and a "
            f"holding without one is outside the {c:.0f}% sector cap.")


def health_line(detail) -> str:
    """The 🏆 Health concentration action line, from `portfolio_health._concentration_score`'s
    `detail`. Plain text (the app escapes it). Order: sector TRIM, name TRIM, sector AT_CAP,
    name AT_CAP; both UNDER states the no-trim, no-hold decision; either band unreadable says
    so (never an all-clear)."""
    try:
        d = detail if isinstance(detail, dict) else {}
        sb = _band.sector_band(d.get("sector_raw_pct"))
        nb = _band.name_band(d.get("max_name_wt"))
        if sb is None and nb is not None and d.get("sector_no_real") is True:
            return _no_real_sector_line(d, nb)
        if sb is None or nb is None:
            return _UNREADABLE
        c, t, e = SECTOR_CEILING, SECTOR_TRIM_TRIGGER, SECTOR_ELEVATED
        n15, n18 = SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER
        s = d.get("sector_raw_name")
        txt = _band.pct_text(d.get("sector_raw_pct"))
        n = d.get("worst_name")
        w = float(d.get("max_name_wt"))
        if sb == _band.TRIM:
            return (f"{s} is {txt}% of your holdings, at or above the {t:.0f}% sector trim "
                    f"trigger: new buys in it are held, and 🏠 Act Today states today's trim "
                    f"of it back to {e:.0f}% of what stays invested.")
        if nb == _band.TRIM:
            return (f"{n} is {w:.1f}% of your book, over the {n18:.0f}% single-name trim "
                    f"trigger: adds to it are held, and 🏠 Act Today states today's trim of "
                    f"it back to {n15:.0f}%.")
        if sb == _band.AT_CAP:
            return (f"{s} is {txt}% of your holdings, at or above your {c:.0f}% sector cap: "
                    f"new buys in it are held, and no trim is made below {t:.0f}%.")
        if nb == _band.AT_CAP:
            return (f"{n} is {w:.1f}% of your book, at or above the {n15:.0f}% single-name "
                    f"cap: adds to it are held, and no trim is made at or below {n18:.0f}%.")
        return (f"No sector or single-name trim or hold: your largest sector ({s}, "
                f"{txt}%) is under your {c:.0f}% sector cap and your largest name "
                f"({n}, {w:.1f}%) is under the {n15:.0f}% single-name cap. Any size 📈 Grow Today, 📋 Watchlist, 📈 Analysis, 🏠 Research or a buy email gives a "
                f"stock keeps its sector at or under {c:.0f}% at the price it was sized at.")
    except Exception:
        return _UNREADABLE

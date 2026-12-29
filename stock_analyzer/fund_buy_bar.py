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

  - `bar_legs`    `score_legs` with a policy failure beating an unread leg
                  (a fund at 70 whose size is unread is "needs 75", not
                  "no decision").
  - `hold_text`   the owner-facing hold wording for every leg (title, body,
                  clears-when, reason), numbers read from `constants`.

Grow's `etf_newpick_eligible` delegates legs 6-9 to `score_legs` /
`up_day_leg` with its legacy reason strings unchanged. The page checks
(`entry_eligibility.check_fund_bar` / `check_fund_up_day`) read the same legs and
this wording (EtfBuyBarSplit C2a, dormant until C2b adds them to
`DEFAULT_CHECKS`).

No text this module builds contains a dollar sign or a bold marker: the banner
interpolates them into raw HTML through `safe_html` inside a markdown block, where
two bare dollar signs render as LaTeX. Money reads in words ("50 million dollars"),
truncated (never rounded up) so a fund just under the floor never reads as the floor.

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
from decimal import Decimal, ROUND_DOWN

from stock_analyzer.constants import (
    COMPOSITE_STRONG_BUY,
    ETF_AUM_THIN_FLOOR_USD,
    MARKET_TONE_BULL_PCT,
)
from stock_analyzer.asset_type import ASSET_TYPE_ETF

LEG_TOTAL_UNREAD = "total_unread"   # etf_total None / non-numeric / non-finite
LEG_AUM_UNREAD = "aum_unread"       # etf_facts None / total_assets None / non-numeric / NaN
LEG_AUM_LOW = "aum_low"             # total_assets < ETF_AUM_THIN_FLOOR_USD (at the floor passes)
LEG_SCORE = "score"                 # etf_total < COMPOSITE_STRONG_BUY (at the bar passes)
LEG_UP_DAY = "up_day"               # tone != "bull" (a None tone counts as not bull)
# Legs the page checks add (never produced by score_legs / up_day_leg except CHECK_FAILED).
LEG_CHECK_FAILED = "check_failed"   # the fund check itself blew up: "the fund check couldn't run"
LEG_GROUP_HELD = "group_held"       # D-G: a fund you hold tracks the same index
LEG_GROUP_UNREAD = "group_unread"   # the fund registry couldn't be read
LEG_DATE_UNREAD = "date_unread"     # the market read's time is missing / naive

# The `check` names a fund hold carries (the page checks live in entry_eligibility).
CHECK_FUND_BAR = "fund_bar"                 # a policy hold: group held, AUM low, score low
CHECK_FUND_BAR_UNREAD = "fund_bar_unread"   # an abstention: a leg couldn't be read
CHECK_FUND_UP_DAY = "fund_up_day"           # a policy hold: funds buy on up days only
NOT_A_BUY_CHECKS = frozenset({CHECK_FUND_BAR, CHECK_FUND_BAR_UNREAD, CHECK_FUND_UP_DAY})

# leg -> the check name its hold carries.
CHECK_BY_LEG = {
    LEG_GROUP_HELD: CHECK_FUND_BAR,
    LEG_AUM_LOW: CHECK_FUND_BAR,
    LEG_SCORE: CHECK_FUND_BAR,
    LEG_UP_DAY: CHECK_FUND_UP_DAY,
    LEG_TOTAL_UNREAD: CHECK_FUND_BAR_UNREAD,
    LEG_AUM_UNREAD: CHECK_FUND_BAR_UNREAD,
    LEG_GROUP_UNREAD: CHECK_FUND_BAR_UNREAD,
    LEG_DATE_UNREAD: CHECK_FUND_BAR_UNREAD,
    LEG_CHECK_FAILED: CHECK_FUND_BAR_UNREAD,
}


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
        # A fault that is not "the composite is missing": its own leg, so the unread
        # wording never blames the composite for an unrelated failure (C1 review (c)).
        return _legs("unread", LEG_CHECK_FAILED)


def bar_legs(bundle) -> dict:
    """`score_legs` with POLICY before ABSTENTION: a fund whose composite is below the
    bar is a hold ("needs 75", true and decisive) even when its fund size is unread, so an
    AUM-unread fund at 70 reads as LEG_SCORE, not as "no decision". Same return shape as
    `score_legs`; likewise an unread composite with a readable fund size under the floor is
    LEG_AUM_LOW. Everything else is `score_legs` unchanged (an AUM-unread fund at the bar
    or above stays unread; an unread composite with a size at or above the floor stays
    unread). Never raises."""
    s = score_legs(bundle)
    try:
        if s["state"] == "unread" and s["leg"] == LEG_AUM_UNREAD:
            total = s["values"]["total"]
            if total is not None and total < COMPOSITE_STRONG_BUY:
                return _legs("hold", LEG_SCORE, total=total)
        elif s["state"] == "unread" and s["leg"] == LEG_TOTAL_UNREAD:
            # An unread composite with a readable fund size under the floor is still the
            # policy hold (a fund this small is never a buy, whatever its score).
            aum = _read_aum(bundle)
            if aum is not None and aum < ETF_AUM_THIN_FLOOR_USD:
                return _legs("hold", LEG_AUM_LOW, aum=aum)
    except Exception:
        return _legs("unread", LEG_CHECK_FAILED)
    return s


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


# ── Wording ──────────────────────────────────────────────────────────────────
_NO_SIZE = "No size is offered."
_UNREAD_BODY = "No buy call until it can be read; re-checked every time you open this page."

_UNREAD_WHY = {
    LEG_TOTAL_UNREAD: "its composite couldn't be read",
    LEG_AUM_UNREAD: "its fund size couldn't be read",
    LEG_GROUP_UNREAD: ("the fund list couldn't be read, so the app can't tell whether "
                       "you hold a fund on the same index"),
    LEG_DATE_UNREAD: "today's market move couldn't be dated",
    LEG_CHECK_FAILED: "the fund check couldn't run",
}


def _plain(text) -> str:
    """No dollar sign and no bold marker survives into a text."""
    return str(text if text is not None else "").replace("**", "").replace("$", "").strip()


def _num(v) -> "float | None":
    """A finite float, else None (bool and non-numbers are not numbers)."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _trunc_1dp(f: float) -> str:
    """`f` to one decimal TOWARD ZERO (74.96 -> "74.9", -0.49 -> "-0.4"), so a hold text
    never prints a figure that reads as clearing the bar it failed. A real composite is
    already one decimal; a live S&P move is not."""
    q = Decimal(repr(f)).quantize(Decimal("0.1"), rounding=ROUND_DOWN)
    return format(abs(q) if q == 0 else q, "f")   # never "-0.0"


def _signed_1dp(f: float) -> str:
    """`_trunc_1dp` with an explicit plus sign on a non-negative figure ("+0.4", "-0.4")."""
    t = _trunc_1dp(f)
    return t if t.startswith("-") else "+" + t


def money_words(v) -> str:
    """A dollar amount in words, no dollar sign: 50_000_000 -> "50 million dollars".
    TRUNCATED to two decimals (never rounded up), so 49_999_999 reads "49.99 million
    dollars" and never as the 50 million floor it is under. A non-finite or non-number
    reads "an unreadable amount". Never raises."""
    f = _num(v)
    if f is None:
        return "an unreadable amount"
    try:
        for div, unit in ((10 ** 9, "billion"), (10 ** 6, "million"), (10 ** 3, "thousand")):
            if abs(f) >= div:
                q = (Decimal(repr(f)) / Decimal(div)).quantize(Decimal("0.01"),
                                                               rounding=ROUND_DOWN)
                return f"{format(q.normalize(), 'f')} {unit} dollars"
        return f"{int(f):,} dollars"
    except Exception:
        return "an unreadable amount"


def _who(ticker) -> str:
    return _plain(ticker).upper() or "this fund"


def hold_text(leg, *, ticker=None, total=None, aum=None, held=None, group=None,
              pct=None) -> dict:
    """The owner-facing wording of one fund hold: ``{reason, clears_when, banner_title,
    banner_body}``. ``leg`` is one of the ``LEG_*`` constants; an unknown leg reads as
    ``LEG_CHECK_FAILED``. Numbers come from `constants` (never literals): the composite bar
    ``COMPOSITE_STRONG_BUY``, the fund-size floor ``ETF_AUM_THIN_FLOOR_USD`` (in words, see
    `money_words`) and ``MARKET_TONE_BULL_PCT``. ``total`` / ``aum`` / ``pct`` are the numbers
    read (a missing one drops its clause); ``held`` / ``group`` name the D-G fund and group.
    ``clears_when`` is a bare condition (the banner reads "Clears when: {clears_when}.");
    None when nothing the owner can wait for clears it (a thin fund). Text only: no dollar
    sign, no bold marker. Never raises."""
    try:
        t = _who(ticker)
        bar = f"{COMPOSITE_STRONG_BUY:g}"
        if leg == LEG_GROUP_HELD:
            h = _plain(held).upper()
            g = _plain(group)
            same = f"the same {g} index" if g else "the same index"
            who_h = h or "a fund"
            reason = f"you already hold {who_h}, which tracks {same}"
            return {
                "reason": reason,
                "clears_when": f"you no longer hold {h}" if h else "you no longer hold that fund",
                "banner_title": f"Not a buy: {reason}",
                "banner_body": f"{_NO_SIZE} 🏠 Grow Today screens {t} out for the same reason.",
            }
        if leg == LEG_AUM_LOW:
            floor = money_words(ETF_AUM_THIN_FLOOR_USD)
            have = f"{t}'s fund assets are {money_words(aum)}" if _num(aum) is not None \
                else f"{t}'s fund assets are small"
            reason = f"{have}, under the floor of {floor}"
            return {
                "reason": reason,
                "clears_when": None,
                "banner_title": f"Not a buy: {reason}",
                "banner_body": f"{_NO_SIZE} 🏠 Grow Today never buys a fund this small.",
            }
        if leg == LEG_SCORE:
            x = _num(total)
            have = f"{t} is {_trunc_1dp(x)}" if x is not None else f"{t} is under that"
            return {
                "reason": f"composite of {bar} or more needed ({have})",
                "clears_when": f"{t}'s composite reaches {bar}",
                "banner_title": f"Not a buy: a fund needs a composite of {bar} or more ({have})",
                "banner_body": f"{_NO_SIZE} 🏠 Grow Today buys a fund only at {bar} or more.",
            }
        if leg == LEG_UP_DAY:
            up = f"{MARKET_TONE_BULL_PCT:g}"
            p = _num(pct)
            now = f"S&P {_signed_1dp(p)}% now, needs +{up}%" if p is not None \
                else f"needs the S&P up {up}%"
            return {
                "reason": f"funds are bought only on an up day ({now})",
                "clears_when": f"a read during the session shows the S&P up {up}% or more",
                "banner_title": f"Not an entry today: funds are bought only on an up day ({now})",
                "banner_body": "No size is offered today. 🏠 Grow Today applies the same rule.",
            }
        why = _UNREAD_WHY.get(leg, _UNREAD_WHY[LEG_CHECK_FAILED])
        return {
            "reason": why,
            "clears_when": "it can be read",
            "banner_title": f"No decision on {t}: {why}",
            "banner_body": _UNREAD_BODY,
        }
    except Exception:
        why = _UNREAD_WHY[LEG_CHECK_FAILED]
        return {"reason": why, "clears_when": "it can be read",
                "banner_title": f"No decision: {why}", "banner_body": _UNREAD_BODY}


def pass_detail(ticker, total, aum, group_checked: bool) -> str:
    """The note a fund that clears the bar carries: "{T} clears the fund bar: composite
    {x:.1f}, fund assets {aum}, no fund you hold tracks the same index" (the last clause only
    when the same-index check ran: ``group_checked``). Never raises."""
    try:
        x = _num(total)
        a = _num(aum)
        out = f"{_who(ticker)} clears the fund bar"
        parts = []
        if x is not None:
            parts.append(f"composite {x:.1f}")
        if a is not None:
            parts.append(f"fund assets {money_words(a)}")
        if group_checked:
            parts.append("no fund you hold tracks the same index")
        return out + (": " + ", ".join(parts) if parts else "")
    except Exception:
        return "the fund bar is cleared"


def up_day_pass_detail(pct) -> str:
    """"Up day: S&P {pct:+.1f}% (bar +{MARKET_TONE_BULL_PCT:g}%)"; the bar alone when the
    move is unreadable. Never raises."""
    try:
        p = _num(pct)
        bar = f"{MARKET_TONE_BULL_PCT:g}"
        return (f"Up day: S&P {p:+.1f}% (bar +{bar}%)" if p is not None
                else f"Up day (bar +{bar}%)")
    except Exception:
        return "Up day"


# The pass note of a fund that is Home's own Grow Today pick on a flat day (owner Q3).
PASS_DETAIL_LISTED = "🏠 Grow Today's own fund pick today (on Home's list)"

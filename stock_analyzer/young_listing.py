"""Gate module: what the app does about a young listing, stated before the buy
(YoungListingPolicy C0; docs/plans/young-listing-policy.md).

A listing with fewer than `TECHNICAL_MIN_BARS` bars has its verdict withheld, so a buy of
one is an owner override. What the owner cannot see today is what the app will then do:

  * the correlated-group check can't measure the name for its first `CORR_MIN_OBS_TRUSTED`
    daily returns, which puts every other app buy and add on "no decision";
  * the app builds no stop for its first `HELD_STOP_MIN_BARS` bars;
  * the trend-break exit can't assess it before `TECHNICAL_MIN_BARS` bars.

`decide` reads the name's own price frame and says which of those hold, from the dates in
`listing_age`. `text` words the decision as plain strings (no `$`, no markdown, no HTML: the
caller escapes). `stop_entry_for` picks Home's own withheld entry for a HELD name, so the
stop clause says what Home says and never guesses a stop state.

PURE: no streamlit, no db, no network, no clock (`today` is passed in as an ET date). Inputs
are never mutated. Nothing here raises into a caller: `decide` returns None on a crash,
and `text(None, ...)` says the check couldn't run. No size, share count, dollar or %
figure appears anywhere (the owner's OverrideStarterSize decision, 2026-12-19, Q0).
Every threshold is imported from constants.

Known limit: a provider-truncated frame of an OLD stock (its history cut short) gives dates
counted from the wrong d0, while the verdict itself stays right (it reads `t_bars`, which is
only ever a count of the bars the provider returned).

Dates: each printed date is the LATER of the d0-based date (`listing_age.dates`) and the date
stepped forward from the last completed session by what the name still needs (a gap in the
history, a missing day, would otherwise print a date that is already past). The stop and group
checks count COMPLETED bars (closes dated before today); the verdict and trend counts include
today's bar, as `bundle_loader` counts them.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from stock_analyzer import fill_session, listing_age
from stock_analyzer.asset_type import ASSET_TYPE_ETF
from stock_analyzer.constants import (
    CORR_MIN_OBS_TRUSTED,
    DETERIORATION_TREND_MA,
    HELD_STOP_MIN_BARS,
    TECHNICAL_MIN_BARS,
)
from stock_analyzer.market_time import ET
from stock_analyzer.pillar_availability import (
    technical_history_short,
    unmeasured_pillars,
    withheld_split,
)
from stock_analyzer.risk_window import session_closes

STATE_NOT_APPLICABLE = "not_applicable"
STATE_NO_DECISION = "no_decision"
STATE_DECIDED = "decided"

SURFACE_WATCHLIST = "watchlist"

_REASON_NO_PRICES = "no price history could be read"
_REASON_PAST_CALENDAR = "its dates run past the market calendar"

_STOP_UNREAD = "No decision on its stop on this page: 🏠 Home's Act Today states it."
_BUY_ANYWAY = "If you buy it anyway:"


# ── small readers ────────────────────────────────────────────────────────────
def _closes_of(entry):
    """The bundle's price frame as a session-dated close Series, or None. The same read as
    `group_cap._closes_of` (a `df` frame wins unless it is None, then `history`), mirrored
    here so this pure module does not import group_cap; a test pins the two equal."""
    if not isinstance(entry, dict):
        return None
    frame = entry.get("df")
    if frame is None:
        frame = entry.get("history")
    return session_closes(frame)


def _today_date(today) -> date:
    """`today` as an ET date: a tz-aware datetime is read in America/New_York first (the hosted
    containers run UTC); a naive datetime or a date is taken as given."""
    if isinstance(today, datetime):
        if today.utcoffset() is not None:
            today = today.astimezone(ET)
        return today.date()
    if isinstance(today, date):
        return today
    raise TypeError("today must be a date")


def _previous_session(d: date) -> date:
    """The last NYSE session strictly before `d` (`d` need not be one). The same rule as
    `data.previous_trading_day`; a test pins the two equal."""
    d -= timedelta(days=1)
    while not fill_session.is_session(d):
        d -= timedelta(days=1)
    return d


def _bars(t_bars, closes) -> int:
    """The bundle's own bar count when it is a number, else the close count."""
    if not isinstance(t_bars, bool) and isinstance(t_bars, (int, float)) and math.isfinite(t_bars):
        return int(t_bars)
    return 0 if closes is None else int(len(closes))


def _fmt(d) -> str:
    """'Fri Nov 20', the same label as `market_trend.fmt_session` (a test pins the two equal;
    that module pulls in the portfolio stack, which a pure gate module does not need)."""
    return fill_session.date_label(d)


# ── Home's withheld entry for a held name ────────────────────────────────────
def stop_entry_for(port_df, ticker, *, from_home_build, book_ready, manual_stops_read):
    """Home's withheld entry for the HELD `ticker`, or None (= unread). The entry is
    `port_df.attrs["score_withheld"]`'s dict for the name, returned as it is (keys
    `stop_state` "auto" / "manual" / "none", `manual_stop`, `stop_reason`, `t_bars`,
    `missing`, built in portfolio.build_portfolio_df). None, never a guess, when:
      1. `book_ready` is not True;
      2. `from_home_build` is not True (the frame is not Home's fresh enriched build; e.g. the
         Watchlist's own book is built with no manual stops and no held stops, so every
         name would read "none");
      3. the frame has no `score_withheld` attr, or it isn't a list;
      4. no entry names the ticker (any case);
      5. `manual_stops_read` is not True (Home's manual stops were published unread).
    Never raises."""
    try:
        if book_ready is not True or from_home_build is not True:
            return None
        if manual_stops_read is not True:
            return None
        attrs = getattr(port_df, "attrs", None)
        if not isinstance(attrs, dict) or "score_withheld" not in attrs:
            return None
        entries = attrs["score_withheld"]
        if not isinstance(entries, list):
            return None
        want = str(ticker).strip().upper()
        for e in entries:
            if isinstance(e, dict) and str(e.get("ticker") or "").strip().upper() == want:
                return e
        return None
    except Exception:
        return None


# ── the decision ─────────────────────────────────────────────────────────────
def _result(state, reason, ticker, held, surface, bundle, bars, n_done, r, dates_, shown,
            split, missing, stop_entry):
    return {
        "state": state, "reason": reason, "ticker": ticker, "held": held, "surface": surface,
        "asset_type": bundle.get("asset_type"), "bars": bars, "completed_bars": n_done,
        "r_before_today": r, "dates": dates_, "shown": shown, "withheld_split": split,
        "missing_pillars": missing, "stop_entry": stop_entry,
    }


def _shown(dts, last_done, n_done):
    """The dates `text` prints: for each check the later of the d0-based date and the date
    stepped forward from the last completed session by the bars it still needs, with the
    same convention as its own `listing_age` field. None when a step leaves the calendar.
      group / stop (completed bars): the first visit with n_done >= need is
        last_done + 1 + (need - n_done) sessions (group needs CORR_MIN_OBS_TRUSTED + 1 closes);
      verdict / trend (today's bar counts): last_done + (need - n_done) sessions."""
    steps = {
        "group_from": 1 + (CORR_MIN_OBS_TRUSTED + 1) - n_done,
        "stop_from": 1 + HELD_STOP_MIN_BARS - n_done,
        "verdict_from": TECHNICAL_MIN_BARS - n_done,
        "trend_from": DETERIORATION_TREND_MA - n_done,
    }
    out = {}
    for key, k in steps.items():
        base = dts.get(key)
        if k < 1 or base is None:                 # the name already has what this check needs
            out[key] = base
            continue
        stepped = listing_age.sessions_after(last_done, k)
        out[key] = None if stepped is None else max(base, stepped)
    return out


def decide(ticker, bundle, *, held, stop_entry, today, surface):
    """The young-listing decision for `ticker`, or None when this function itself crashes.

    `bundle` is the analysis bundle (`df` / `history` price frame, `t_bars`, `asset_type`,
    the availability flags); `held` whether the name is held; `stop_entry` the result of
    `stop_entry_for` (ignored when not held); `today` an ET date; `surface` "analysis" |
    "research" | "watchlist". A dict with `state`:
      "not_applicable"  history reaches `TECHNICAL_MIN_BARS`, or the verdict is not
                        withheld on its technical pillar, or the technical gap isn't a
                        short history (a flat quote);
      "no_decision"     (+ `reason`) no prices, a frame behind `today`, or dates past the
                        market calendar;
      "decided"         the lines `text` words.
    plus `ticker`, `held`, `surface`, `asset_type`, `bars`, `r_before_today` (daily
    returns on bars dated strictly before `today`), `dates` (`listing_age.dates`),
    `withheld_split`, `missing_pillars` and `stop_entry` (a copy), `completed_bars` (closes
    dated strictly before `today`) and `shown` (the dates `text` prints; see the module
    docstring). There is no trade-date input: the dates count from the name's first close."""
    try:
        return _decide(ticker, bundle, bool(held), stop_entry, today, surface)
    except Exception:
        return None


def _decide(ticker, bundle, held, stop_entry, today, surface):
    t_bars = bundle.get("t_bars")
    closes = _closes_of(bundle)
    bars = _bars(t_bars, closes)
    split = tuple(withheld_split(bundle))
    missing = list(unmeasured_pillars(bundle))
    entry = dict(stop_entry) if (held and isinstance(stop_entry, dict)) else None

    def out(state, reason=None, n_done=None, r=None, dates_=None, shown=None):
        return _result(state, reason, ticker, held, surface, bundle, bars, n_done, r, dates_,
                       shown, split, missing, entry)

    if bars >= TECHNICAL_MIN_BARS or not split[0] or not technical_history_short(t_bars):
        return out(STATE_NOT_APPLICABLE)

    day = _today_date(today)
    if closes is None or len(closes) == 0:
        return out(STATE_NO_DECISION, _REASON_NO_PRICES)
    d0 = closes.index[0].date()
    dts = listing_age.dates(d0)
    if dts is None:
        return out(STATE_NO_DECISION, _REASON_NO_PRICES)
    before = [ts.date() for ts in closes.index if ts.date() < day]
    n_done = len(before)                          # completed bars: closes dated before today
    r = max(n_done - 1, 0)
    last = closes.index[-1].date()
    prev = _previous_session(day)
    if last < prev:
        return out(STATE_NO_DECISION, f"its prices are behind (last bar {_fmt(last)})",
                   n_done, r, dts)
    shown = _shown(dts, before[-1] if before else prev, n_done)
    if any(v is None for v in dts.values()) or any(v is None for v in shown.values()):
        return out(STATE_NO_DECISION, _REASON_PAST_CALENDAR, n_done, r, dts)
    return out(STATE_DECIDED, None, n_done, r, dts, shown)


# ── the words ────────────────────────────────────────────────────────────────
def _lead(tk: str, held: bool) -> str:
    return (f"No decision on what {tk} puts on hold" if held
            else f"No decision on what buying {tk} would put on hold")


def _and_join(parts) -> str:
    parts = [str(p) for p in parts]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _protection(entry) -> str:
    """The held name's stop clause, the sentences of `util.score_withheld_banner_text`
    (auto / manual / none), without its lead and with a bare price (the render escapes).
    An entry with no `stop_state`, or one outside auto / manual / none, is unread: util
    reads it as auto (a legacy entry), but a buy page claims a stop only on a known state."""
    if not isinstance(entry, dict):
        return _STOP_UNREAD
    state = entry.get("stop_state")
    if state not in ("auto", "manual", "none"):
        return _STOP_UNREAD
    if state == "manual":
        try:
            mine = f"your manual stop ({float(entry.get('manual_stop')):.2f})"
        except (TypeError, ValueError):
            mine = "your manual stop"
        return f"Only {mine} and concentration limits protect it."
    if state == "none":
        if entry.get("stop_reason") == "short_history":
            no_stop = f"No stop can be built yet ({HELD_STOP_MIN_BARS} sessions needed)"
        else:
            no_stop = "No stop could be built for it"
        return f"{no_stop}, so only concentration limits protect it."
    return "Only its stop and concentration limits protect it."


def _decided_lines(d: dict, tk: str, held: bool) -> list:
    shown = d["shown"]
    vf, gf, sf, tf = (_fmt(shown["verdict_from"]), _fmt(shown["group_from"]),
                      _fmt(shown["stop_from"]), _fmt(shown["trend_from"]))
    bars, r, n_done = d["bars"], d["r_before_today"], d["completed_bars"]
    tech, other = d["withheld_split"]
    verdict_word = "No add today" if held else "Not a buy"
    lines = []

    # 1. the decision first (W1)
    if d["surface"] == SURFACE_WATCHLIST and d["asset_type"] == ASSET_TYPE_ETF:
        lines.append(f"{verdict_word}: the Watchlist gives funds no verdict, and its price history "
                     "is too short for the group, stop and trend checks "
                     f"({bars} of {TECHNICAL_MIN_BARS} sessions).")
    elif not other:
        lines.append(f"{verdict_word}: its verdict is withheld until about {vf}.")
    else:
        lines.append(f"{verdict_word}: its verdict is withheld.")
        needs = [m for m in d["missing_pillars"] if m != "Technical"]
        if needs:
            lines.append(f"Its technical trend is measured from about {vf}; its verdict also "
                         f"needs {_and_join(needs)}.")

    # 2. a bought-anyway block header, not held only
    if not held:
        lines.append(_BUY_ANYWAY)

    # 3. the group check
    if r < CORR_MIN_OBS_TRUSTED:
        if held:
            lines.append(f"{tk} keeps every other app buy and add on no decision until about "
                         f"{gf}: the correlated-group check can't measure it yet ({r} of "
                         f"{CORR_MIN_OBS_TRUSTED} daily returns).")
        else:
            lines.append(f"If bought now, it would put every other app buy and add on no "
                         f"decision until about {gf}: the correlated-group check can't "
                         f"measure it yet ({r} of {CORR_MIN_OBS_TRUSTED} daily returns). "
                         "After that it counts in the group cap like any holding.")

    # 4. the stop
    if held:
        lines.append(_protection(d.get("stop_entry")))
    elif n_done < HELD_STOP_MIN_BARS:
        lines.append(f"If bought now, it would have no automatic stop until about {sf}; until "
                     "then only concentration limits would protect it.")

    # 5. the trend-break exit
    lines.append(f"The trend-break exit can't assess it until about {tf}.")
    return lines


def text(decision, ticker, *, held=False) -> list:
    """Plain-text lines for a `decide` result: [] when not applicable; one "No decision on
    what ... would put on hold: ..." line when the check couldn't run (None) or has no
    decision; else the decision line (opening "Not a buy" / "No add today") followed by the
    group, stop and trend-break lines. No `$`, markdown or HTML (callers escape), no sizes.
    The held flag comes from the decision itself when there is one. Never raises."""
    tk = str(ticker).strip().upper()
    try:
        if decision is None:
            return [f"{_lead(tk, held)}: the check couldn't run."]
        held = bool(decision.get("held"))
        state = decision.get("state")
        if state == STATE_NOT_APPLICABLE:
            return []
        if state == STATE_NO_DECISION:
            return [f"{_lead(tk, held)}: {decision.get('reason')}."]
        return _decided_lines(decision, tk, held)
    except Exception:
        return [f"{_lead(tk, bool(held))}: the check couldn't run."]

"""Gate module: one per-name stop line for holdings whose stop is built from a price
history with a hole in it (YahooCloseLagNoFallback C2, owner 2026-12-23).

Two causes, either of which makes today's automatic stop a LIMITED-basis stop that Home
used to word as "check them against your broker":

  behind  Yahoo has not published the daily bar for the previous trading session M
          (`data.previous_trading_day(as_of)`), so the frame the stop was built from ends
          before M (`last_session < M`);
  gap     a trading day is missing from the middle of the history and the last bar is still
          inside the shadow of it (`gap_held`, HistoryHoleInvisible).

The decision is already made by the stop builder; this module only states it per name so
the owner reads what the stop check in 🔴 Act Today is using, not a disclaimer:

  split(held_stops, manual_stops, as_of) -> {"tickers", "rows", "rest", "missing",
      "gap_days", "tier"}
      rows   the "approx" names (`young_holding_stop.split_stop_rows`) on a partial basis,
             with an ok episode, not a buy-day result, and at least one cause; each carries
             ticker, stop (composed with the manual stop), is_manual, kind, causes,
             floor_date, carry_date, last_session, reason, gap_days, gap_sessions_left,
             no_trail (the result's trailing component is None, whatever the kind) and
             history_covered (the frame reached back the warm-up; a missing value counts
             as True).
             kind: "held" (the saved full-history stop applied / not binding and the shown
             stop is at or above it), "carried" (the carried stop applied), "notrail" (a gap
             row with no trailing part), "short" (anything else), in that precedence;
      rest   the remaining "approx" (ticker, label, note) tuples (the per-row banner);
      tier   "info" when every row is "held", "warning" otherwise, None with no rows.
  read_times(state, tickers, as_of, now) -> {"last", "next"} | None
  home_markdown(view, read_times=None) -> str | None   (`\\$` escaped)
  email_lines(view) -> [str]                            (plain text, no clock time)
  email_footer_lines(held_stops, manual_stops, as_of) -> [str]

Pure (no streamlit, no I/O); every public function never raises. No threshold lives here:
the shadow length and the re-read interval are the stop builder's / C1's own constants.
"""
from __future__ import annotations

import math
from datetime import date, datetime

from stock_analyzer import constants as _C
from stock_analyzer import held_stop as _hs
from stock_analyzer import held_stop_carry as _hsc
from stock_analyzer import held_stop_floor as _hsf
from stock_analyzer import held_stop_wiring as _hsw
from stock_analyzer import market_time as _mt
from stock_analyzer import young_holding_stop as _yhs
from stock_analyzer.data import previous_trading_day as _previous_trading_day
from stock_analyzer.protective_resend import footer_key as _footer_key
from stock_analyzer.session_labels import _clock_text, _day_label

KIND_HELD = "held"
KIND_CARRIED = "carried"
KIND_NOTRAIL = "notrail"
KIND_SHORT = "short"

CAUSE_BEHIND = "behind"
CAUSE_GAP = "gap"

TIER_INFO = "info"
TIER_WARNING = "warning"

_REASON_NONE = "none is saved for this position yet"
_REASON_FUTURE = "the saved one is dated after today"
_REASON_CHECK_FAILED = "the saved-stop check failed"
_REASON_UNREADABLE = "the saved stops couldn't be read"
_REASON_NA = "no saved stop applies to it"


# ── small helpers ────────────────────────────────────────────────────────────
def _d(v) -> date | None:
    """A date from a date / datetime / ISO string, else None."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _seq(v) -> tuple:
    return tuple(v) if isinstance(v, (tuple, list, set, frozenset)) else ()


def _empty_view() -> dict:
    return {"tickers": frozenset(), "rows": [], "rest": [], "missing": None,
            "gap_days": (), "tier": None}


def missing_session(as_of: date) -> date:
    """M: the last trading session before `as_of`; Yahoo's frame should hold its bar."""
    return _previous_trading_day(as_of)


def is_behind(result, as_of) -> bool:
    """True when `result`'s last completed bar is before M. Never raises."""
    try:
        if not isinstance(result, dict):
            return False
        last = _d(result.get("last_session"))
        if last is None:
            return False
        return last < missing_session(as_of)
    except Exception:
        return False


def _reason_text(floor: dict) -> str:
    """Why the saved full-history stop is not what holds the stop today."""
    state = floor.get("state")
    reason = str(floor.get("reason") or "")
    if state == _hsf.NONE:
        return _REASON_FUTURE if _hsf._code(reason) == _hsf.R_FUTURE else _REASON_NONE
    if state == _hsf.INVALID:
        return _hsf._why(_hsf._code(reason))
    if state == _hsf.UNREADABLE:
        return (_REASON_CHECK_FAILED if reason.startswith(_hsw.FLOOR_CHECK_FAILED)
                else _REASON_UNREADABLE)
    if state in (_hsf.APPLIED, _hsf.NOT_BINDING):
        return _hsf._why("")
    return _REASON_NA


def _kind(floor: dict, carry: dict, stop, gap: bool, components) -> str:
    if floor.get("state") in (_hsf.APPLIED, _hsf.NOT_BINDING):
        fv = _yhs._num(floor.get("value"))
        if fv is not None and stop is not None and stop >= round(fv, 2):
            return KIND_HELD
    if carry.get("state") == _hsc.APPLIED:
        return KIND_CARRIED
    if gap and isinstance(components, dict) and components.get("trailing") is None:
        return KIND_NOTRAIL
    return KIND_SHORT


def _row(ticker: str, res: dict, ms: dict, as_of: date) -> dict | None:
    if res.get("basis") != "partial" or res.get("episode_status") != "ok":
        return None
    if res.get("buy_day") or res.get("buy_day_path"):
        return None
    causes = set()
    if is_behind(res, as_of):
        causes.add(CAUSE_BEHIND)
    if res.get("gap_held") is True:
        causes.add(CAUSE_GAP)
    if not causes:
        return None
    auto = _yhs._num(res.get("stop"))
    if auto is not None and not auto > 0:
        auto = None
    stop, is_manual = _hs.compose_with_manual(auto, _yhs._manual_price(ms.get(ticker)))
    floor, carry = _dict(res.get("floor")), _dict(res.get("carry"))
    kind = _kind(floor, carry, stop, CAUSE_GAP in causes, res.get("components"))
    gap_days = tuple(sorted({g for g in (_d(x) for x in _seq(res.get("gap_days")))
                             if g is not None}))
    left = _yhs._count(res.get("gap_sessions_left"))
    comps = res.get("components")
    # no trailing part = the result's trailing component is None (independent of `kind`:
    # a carried or held row can have none); a missing coverage value counts as covered
    no_trail = isinstance(comps, dict) and comps.get("trailing") is None
    return {"ticker": ticker, "stop": stop, "is_manual": bool(is_manual), "kind": kind,
            "auto": None if auto is None else round(auto, 2),
            "causes": frozenset(causes), "floor_date": _d(floor.get("row_as_of")),
            "carry_date": _d(carry.get("set_on")), "last_session": _d(res.get("last_session")),
            "reason": _reason_text(floor) if kind in (KIND_CARRIED, KIND_SHORT) else "",
            "gap_days": gap_days, "gap_sessions_left": left, "no_trail": bool(no_trail),
            "history_covered": res.get("history_covered") is not False}


def split(held_stops, manual_stops, as_of) -> dict:
    """See the module docstring. Never raises: on any error `rows` is [] and `rest` is
    whatever the approx list was (the per-row banner then carries every name)."""
    approx: list = []
    try:
        approx = list(_yhs.split_stop_rows(held_stops, manual_stops)["approx"])
        ms = manual_stops if isinstance(manual_stops, dict) else {}
        by_ticker = {str(k).strip().upper(): v for k, v in held_stops.items()}
        rows = []
        for ticker, _label, _note in approx:
            res = by_ticker.get(ticker)
            row = _row(ticker, res, ms, as_of) if isinstance(res, dict) else None
            if row is not None:
                rows.append(row)
        rows.sort(key=lambda r: r["ticker"])
        names = frozenset(r["ticker"] for r in rows)
        behind = any(CAUSE_BEHIND in r["causes"] for r in rows)
        return {"tickers": names, "rows": rows,
                "rest": [a for a in approx if a[0] not in names],
                "missing": missing_session(as_of) if behind else None,
                "gap_days": tuple(sorted({g for r in rows if CAUSE_GAP in r["causes"]
                                          for g in r["gap_days"]})),
                "tier": (None if not rows else
                         TIER_INFO if all(r["kind"] == KIND_HELD for r in rows)
                         else TIER_WARNING)}
    except Exception:
        out = _empty_view()
        out["rest"] = approx
        return out


def read_times(state, tickers, as_of, now) -> dict | None:
    """{"last": ET datetime of the newest re-read, "next": ET datetime the oldest read is
    due} over the C1 re-read state of `tickers` on `as_of`, or None when no stale,
    unfailed read matches or the next one is already due. `now` is epoch seconds."""
    try:
        want = {str(t) for t in tickers}
        today = _d(as_of)
        times: list[float] = []
        for key, e in list(state.items()):
            if not isinstance(key, tuple) or not key or str(key[0]) not in want:
                continue
            if not isinstance(e, dict) or _d(e.get("et_date")) != today:
                continue
            if not e.get("stale") or e.get("failed_at") is not None:
                continue
            fa = e.get("fetched_at")
            if isinstance(fa, bool) or not isinstance(fa, (int, float)) or not math.isfinite(fa):
                continue
            times.append(float(fa))
        if not times:
            return None
        nxt = min(times) + _C.HELD_STOP_STALE_REFETCH_SEC
        if nxt <= float(now):
            return None
        return {"last": datetime.fromtimestamp(max(times), _mt.ET),
                "next": datetime.fromtimestamp(nxt, _mt.ET)}
    except Exception:
        return None


# ── text ─────────────────────────────────────────────────────────────────────
def _s(n: int, one: str = "", many: str = "s") -> str:
    return one if n == 1 else many


def _minutes() -> int:
    return int(_C.HELD_STOP_STALE_REFETCH_SEC) // 60


def _days(gdays) -> str:
    return ", ".join(_day_label(g) for g in gdays)


def _list(names) -> str:
    return ", ".join(sorted(names))


def _parts(view: dict) -> dict:
    """The pieces both renderers share (plain text; escaping is the caller's)."""
    rows = view["rows"]
    n = len(rows)
    holdings = f"{n} holding{_s(n)}"
    behind = [r["ticker"] for r in rows if CAUSE_BEHIND in r["causes"]]
    grows = [r for r in rows if CAUSE_GAP in r["causes"]]
    gap = [r["ticker"] for r in grows]
    # ONE criterion for "no trailing part": the result's trailing component is None
    gtrail = [r for r in grows if not r["no_trail"]]
    gnone = [r for r in grows if r["no_trail"]]
    gdays = _seq(view.get("gap_days"))
    plural = len(gdays) > 1
    m_label = _day_label(view["missing"]) if view.get("missing") is not None else "the last session"
    that = "those days" if plural else "that day"
    # a trailing part's start is promised only when every no-trailing row's frame reaches back
    # the warm-up (a young listing waits on its own 60-bar warm-up, which the gap does not end)
    none_covered = bool(gnone) and all(r["history_covered"] for r in gnone)
    # "its entry level or a profit-lock level" only when no no-trailing row is held by a saved
    # or carried stop (its bullet / the held line say what it is)
    entry_ok = all(r["kind"] not in (KIND_HELD, KIND_CARRIED) for r in gnone)

    def _k(rs):
        lefts = [r["gap_sessions_left"] for r in rs if r["gap_sessions_left"] is not None]
        return max(lefts) if lefts else None

    k = _k(gtrail if gtrail else gnone)
    gtxt = _days(gdays) if gdays else "A trading day"
    nn, nt = len(gnone), len(gtrail)
    none_line = (f"{gtxt} missing in: {_list(r['ticker'] for r in gnone)}; "
                 f"{'these have' if nn > 1 else 'it has'} no trailing part"
                 + (f": {'each is' if nn > 1 else 'it is'} its entry level or a profit-lock "
                    "level." if entry_ok else "."))
    trail_line = (f"{gtxt} missing in: {_list(r['ticker'] for r in gtrail)}; "
                  + (f"the trailing part of each of these stays at its level from before {that}."
                     if nt > 1 else
                     f"its trailing part stays at its level from before {that}."))
    mix = bool(behind) and bool(gap)
    nb = len(behind)
    causes: list[str] = []
    gap_only_all_none = False
    if mix:
        head = f"Stops today for {holdings}: Yahoo's daily price history is incomplete."
        causes.append(f"No daily bar for {m_label} in: {_list(behind)}; "
                      f"{'their stops are' if nb > 1 else 'its stop is'} built without it.")
        causes += ([trail_line] if gtrail else []) + ([none_line] if gnone else [])
    elif behind:
        head = (f"Stops today for {holdings}: Yahoo's price history has no daily bar for "
                f"{m_label}, so {'these stops are' if nb > 1 else 'this stop is'} built "
                "without it.")
    else:
        what = (f"is missing {_days(gdays)} ({'trading days' if plural else 'a trading day'})"
                if gdays else "has a missing trading day")
        if gtrail and gnone:
            # both kinds of gap row: name the groups, one line each
            head = f"Stops today for {holdings}: Yahoo's price history {what}."
            causes += [trail_line, none_line]
            mix = True        # renderers: head, the group lines, then the stop check
        elif gnone:
            gap_only_all_none = True
            more = f" or within {k} more session{_s(k)}" if k is not None else ""
            promise = (f"a trailing part starts once the price history has {that}{more}"
                       if none_covered else "")
            body = (f"{'these stops have' if nn > 1 else 'this stop has'} no trailing part"
                    + (f": {'each is' if nn > 1 else 'it is'} its entry level or a "
                       "profit-lock level" if entry_ok else "")
                    + (f", and {promise}" if promise else "") + ".")
            head = f"Stops today for {holdings}: Yahoo's price history {what}, so {body}"
        else:
            head = (f"Stops today for {holdings}: Yahoo's price history {what}, so the "
                    f"trailing part of {'these stops stays' if nt > 1 else 'this stop stays'}"
                    f" at its level from before {that}.")
    gap_sentence = ""
    # (the all-no-trailing gap-only head already says it; a no-trailing group promises a
    # start only when every one of its rows is covered)
    if gap and not gap_only_all_none and (gtrail or none_covered):
        tail = f" or within {k} more session{_s(k)}" if k is not None else ""
        verb = "resumes" if gtrail else "starts"
        who = f"For {_list(r['ticker'] for r in gtrail)}, a" if (gtrail and gnone) else "A"
        gap_sentence = (f"{who} profit-lock level earned on a later close still applies, and the "
                        f"trailing part {verb} once the price history has {that}{tail}.")
    held = [r for r in rows if r["kind"] == KIND_HELD]
    floor_dates = {r["floor_date"] for r in held}
    held_head, newest = "", None
    if held:
        known = {d for d in floor_dates if d is not None}
        newest = max(known) if known else None
        if len(floor_dates) == 1 and newest is not None:
            held_head = f"At or above the app's {_day_label(newest)} stop:"
        else:
            held_head = ("At or above the app's last saved full-history stop"
                         + (f" ({_day_label(newest)} unless noted):" if newest is not None
                            else ":"))
    bullets = []
    for r in rows:
        if r["kind"] == KIND_HELD:
            continue
        price = _yhs._usd(r["stop"]) if r["stop"] is not None else "no stop"
        mine = " (your stop)" if r["is_manual"] else ""
        t = r["ticker"]
        if r["is_manual"]:
            # the owner's own price is the stop in force: none of the app-only clauses apply
            body = ("your stop is in force; it is at or above the app's own stop today, "
                    f"{_yhs._usd(r['auto'])}." if r["auto"] is not None
                    else "your stop is in force.")
        elif r["kind"] == KIND_CARRIED:
            c = _day_label(r["carry_date"]) if r["carry_date"] else "an earlier day"
            body = (f"held by the stop carried from {c}; the saved full-history stop "
                    f"couldn't be used ({r['reason']}).")
        elif r["kind"] == KIND_NOTRAIL:
            gd = r["gap_days"]
            gtext = _days(gd) if gd else "a trading day"
            more = (f" or within {r['gap_sessions_left']} more "
                    f"session{_s(r['gap_sessions_left'])}"
                    if r["gap_sessions_left"] is not None else "")
            # a young listing's trailing part waits on its warm-up, which the gap doesn't end
            gets = (f"; it gets one once the history has "
                    f"{'those days' if len(gd) > 1 else 'that day'}{more}"
                    if r["history_covered"] else "")
            body = f"no trailing part today (the price history is missing {gtext}){gets}."
        elif CAUSE_BEHIND in r["causes"]:
            lst = _day_label(r["last_session"]) if r["last_session"] else "an earlier day"
            body = (f"built from the price history up to {lst} only; the saved full-history "
                    f"stop couldn't be used ({r['reason']}), so it can be lower than on "
                    "earlier days.")
        else:
            gd = r["gap_days"]
            body = ("built with its trailing part held at its level from before "
                    f"{'those days' if len(gd) > 1 else 'that day'}; the saved full-history "
                    f"stop couldn't be used ({r['reason']}), so it can be lower than on "
                    "earlier days.")
        bullets.append((t, price + mine, body))
    held_items = [(r["ticker"], _yhs._usd(r["stop"]) if r["stop"] is not None else "no stop",
                   " (your stop)" if r["is_manual"] else "",
                   (f" (from {_day_label(r['floor_date'])})"
                    if len(floor_dates) > 1 and r["floor_date"] is not None
                    and r["floor_date"] != newest else ""))
                  for r in held]
    return {"head": head, "causes": causes, "mix": mix, "gap_sentence": gap_sentence,
            "held_head": held_head, "held_items": held_items, "bullets": bullets}


def home_markdown(view, read_times=None) -> str | None:
    """The Home line (markdown, every `$` escaped), or None when no holding is on it."""
    try:
        if not isinstance(view, dict) or not view.get("rows"):
            return None
        p = _parts(view)
        check = "The stop check in 🔴 Act Today uses the stops below."
        out = [f"🕒 **{p['head']}**" + ("" if p["mix"] else f" {check}")]
        out += p["causes"]
        if p["mix"]:
            out.append(check)
        if p["gap_sentence"]:
            out.append(p["gap_sentence"])
        if p["held_items"]:
            out.append(p["held_head"] + " " + " · ".join(
                f"**{t}** {price}{mine}{frm}" for t, price, mine, frm in p["held_items"]))
        if p["bullets"]:
            out.append("\n".join(f"- **{t}** {price}: {body}" for t, price, body in p["bullets"]))
        tail = f"🏠 Home re-reads Yahoo at most every {_minutes()} minutes while this shows"
        if isinstance(read_times, dict) and read_times.get("last") and read_times.get("next"):
            tail += (f" (last read {_clock_text(read_times['last'])} ET; next on the first "
                     f"Home load from {_clock_text(read_times['next'])} ET).")
        else:
            tail += "."
        out.append(tail)
        return _yhs.md_dollars("\n\n".join(out))
    except Exception:
        return None


def email_lines(view) -> list[str]:
    """The same statement as plain lines for the pre-market email footer (no markdown, no
    clock time). [] when no holding is on it."""
    try:
        if not isinstance(view, dict) or not view.get("rows"):
            return []
        p = _parts(view)
        check = "This email's stop check used these stops."
        lines = [p["head"] + ("" if p["mix"] else f" {check}")]
        lines += p["causes"]
        if p["mix"]:
            lines.append(check)
        if p["gap_sentence"]:
            lines.append(p["gap_sentence"])
        if p["held_items"]:
            lines.append(p["held_head"] + " " + ", ".join(
                f"{t} {price}{mine}{frm}" for t, price, mine, frm in p["held_items"]) + ".")
        lines += [f"{t} {price}: {body}" for t, price, body in p["bullets"]]
        lines.append(f"🏠 Home re-reads Yahoo at most every {_minutes()} minutes and rebuilds "
                     "these stops if the bar appears.")
        return lines
    except Exception:
        return []


def email_footer_lines(held_stops, manual_stops, as_of) -> list[str]:
    """The pre-market email footer: `young_holding_stop.plain_notes` unchanged when no
    holding is on the line, else this module's lines plus the base lines of every other
    name. Never raises (on an error the base lines, or [])."""
    base: list[str] = []
    try:
        base = list(_yhs.plain_notes(held_stops, manual_stops))
        view = split(held_stops, manual_stops, as_of)
        lines = email_lines(view)
        if not lines:
            return base
        return lines + [b for b in base if _footer_key(b) not in view["tickers"]]
    except Exception:
        return base

"""Which of today's sell checks couldn't fully run, and how every surface says so (pure).

Why this exists (docs/plans/sell-check-unread-3c.md, C4a; bug-register rows
DetSpyFail-Home and the "all-clear over an unchecked sell check" class): two of the
Brief's sell checks can fail on data and, on a quiet day, read as "nothing to act on":

* the de-risk (risk-off) check (`risk_off_check.derisk_unchecked`: the Brief's
  `risk_off_unchecked` dict, with a "short" since C4a);
* the deterioration check, when the S&P 500 6-month history couldn't be read (or is
  too short) so the relative-strength leg couldn't run and only drawdown depth was
  judged (the Brief's `deterioration_basis == "depth_only"`, C4b).

This module is the ONE place that decides which of them are in play (`items`) and
words them for Home's Act Today header and warnings, the Summary page, the dock (via
the header short), the Signals headline and the AI snapshot. A surface prints these
lines instead of re-deriving the decision, so they cannot drift (the
decision-consistency plan registers this as the single source for "not an all-clear").

(1b) SellInputsNotice (docs/plans/sell-inputs-notice.md) adds five more kinds from the Brief's
`sell_inputs` dict and its `premortem_unread` key: holding_unpriced (K1), manual_stops_unread
(K2), no_stop (K3), premortem_unread (K4) and deterioration_benchmark_stale (K5, a "read old
data" kind: `STALE_KINDS`). One input is one count: K3's names fold into K2 when the manual stops
are unread, and K3 leaves out every K1 ticker. A Brief without `sell_inputs` (not wired, or
memoised before it existed) says nothing for K1, K2, K3 and K5. R7 C1 adds K6 (macro_unread, from
`sell_inputs["macro_unread"] is True`): the macro-event calendar couldn't be read, so no pre-event
trim or macro card could be raised; an absent key or False says nothing.

Display only: it never creates, removes or resizes a card, and arming of the
risk-off trim is untouched. No constant, no threshold. Reads a Brief with `.get`, so
a Brief memoised before these keys existed reads as "nothing extra to say" (the
risk-off item keeps working off `risk_off_unchecked`, with the legacy short).

Pure: no clock, no streamlit, no db. Never raises. Plain text only (no `$`, no `**`,
no HTML), so every line is safe in `st.warning` / `st.caption`.
"""
from __future__ import annotations

from stock_analyzer import benchmark_age
from stock_analyzer import protective_coverage
from stock_analyzer import risk_off_check
from stock_analyzer import withheld_sell_check

KIND_UNPRICED = "holding_unpriced"
KIND_MANUAL_STOPS = "manual_stops_unread"
KIND_NO_STOP = "no_stop"
KIND_DETERIORATION = "deterioration_depth_only"
KIND_DET_BENCHMARK = "deterioration_benchmark_stale"
KIND_RISK_OFF = "risk_off"
KIND_BENCHMARK = "benchmark_stale"
KIND_PREMORTEM = "premortem_unread"
KIND_MACRO_UNREAD = "macro_unread"
# "Read old data" kinds: the check ran, on an old bar. Every other kind is "couldn't run".
STALE_KINDS = frozenset({KIND_BENCHMARK, KIND_DET_BENCHMARK})

DEPTH_ONLY_SHORT = "exit check couldn't fully run"
_MANY_SHORT = "{n} sell checks couldn't fully run"
_MANY_STALE_SHORT = "{n} sell checks read old data"
_MIXED_SHORT = "{u} sell check{us} couldn't fully run, {k} read old data"
_NO_TRADE = "No trade calls today, but this is not an all-clear: "
_SNAPSHOT_HEAD = ("Sell checks that couldn't run today (say this in the narrative; "
                  "today is not an all-clear):")
_SNAPSHOT_HEAD_STALE = ("Sell checks that couldn't fully run or read old data today (say this "
                        "in the narrative; today is not an all-clear):")
_PHRASE = "couldn't run"
_PHRASE_STALE = "couldn't run or read old data"
UNPRICED_NOT_CONFIRMED_SHORT = "holding check couldn't be confirmed"


def _depth_only_text() -> str:
    """The email footer's depth-only sentence, verbatim (one wording source)."""
    try:
        lines = protective_coverage.email_lines(
            None, lane="premarket", deterioration_basis="depth_only")
        if lines:
            return str(lines[0])
    except Exception:
        pass
    return "Deterioration exits were checked on drawdown depth only today."


def _risk_off_item(value):
    """The risk-off item, or None when the check ran / the value isn't a disclosure."""
    if not isinstance(value, dict):
        return None
    text = value.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    short = value.get("short")
    if not isinstance(short, str) or not short.strip():
        short = risk_off_check.SHORT_NOT      # a Brief memoised before C4a has no short
    return {"kind": KIND_RISK_OFF, "short": short, "text": text}


def _benchmark_item(kept):
    """The "de-risk check read old data" item (sell-check 3C C8, BenchmarkBarAge): the KEPT stale
    legs only (a stale leg that reads risk-off, so the check ran and armed on an old bar), or
    None when there are none. The text has no leading warning sign: every surface adds its own."""
    short = benchmark_age.kept_short(kept)
    text = benchmark_age.note(kept, icon=False, trims_armed=True)   # only here: trims exist
    if short is None or text is None:
        return None
    return {"kind": KIND_BENCHMARK, "short": short, "text": text}


def _tick(value) -> str:
    """A display ticker: stripped, upper-cased, with markup characters removed; "" if unusable."""
    try:
        t = str(value).strip().upper()
    except Exception:
        return ""
    for ch in "$<>*":
        t = t.replace(ch, "")
    t = t.strip()
    return "" if t in ("", "NAN", "NONE") else t


def _join(names) -> str:
    """"A", "A and B", "A, B and C"."""
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _count(value):
    """A non-negative int count (a bool is not a count), else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _unpriced_item(si):
    """(item | None, tickers left out): K1. `si["unpriced"]` is `buy_check_state.unpriced_holdings`:
    a dict {ticker: ...} (some holding had no usable price), `{}` (checked, every holding priced:
    nothing to say) or None (couldn't be confirmed: still steps down, owner U5). A missing key (not
    wired) or any other value says nothing."""
    if "unpriced" not in si:
        return None, set()
    raw = si["unpriced"]
    if raw is None:
        return ({"kind": KIND_UNPRICED, "short": UNPRICED_NOT_CONFIRMED_SHORT,
                 "text": ("It couldn't be confirmed that every holding was priced this run, so a "
                          "holding may have had no stop, exit or de-risk check. Today's calls cover "
                          "the holdings that priced; this clears on a refresh that confirms "
                          "every holding priced.")}, set())
    if not isinstance(raw, dict):
        return None, set()
    names = sorted({t for t in (_tick(k) for k in raw) if t})
    if not names:
        return None, set()
    one = len(names) == 1
    text = (f"{_join(names)} {'was' if one else 'were'} left out of today's portfolio figures "
            f"(no price from any provider, or {'its' if one else 'their'} shares or cost on "
            "record can't be used), so "
            f"{'its' if one else 'their'} stop, exit and de-risk checks didn't run and the sector "
            "and single-name size limits and the portfolio beta were measured without "
            f"{'it' if one else 'them'}. No stop, exit or de-risk decision on "
            f"{'it' if one else 'them'} today; this clears when {'it' if one else 'they'} "
            f"{'prices' if one else 'price'} again (refresh 🏠 Home).")
    short = f"{names[0]} couldn't be checked" if one else f"{len(names)} holdings couldn't be checked"
    return {"kind": KIND_UNPRICED, "short": short, "text": text}, set(names)


def _stopless_rows(value, skip) -> list:
    """[(ticker, why, bars, need)] from `si["stopless"]`, deduplicated, without `skip` tickers.
    `why` is "short_history" only when both counts are readable, else "other"."""
    if not isinstance(value, (list, tuple)):
        return []
    out, seen = [], set(skip)
    for row in value:
        if not isinstance(row, dict):
            continue
        t = _tick(row.get("ticker"))
        if not t or t in seen:
            continue
        seen.add(t)
        bars, need = _count(row.get("bars")), _count(row.get("need"))
        short = row.get("reason") == "short_history" and bars is not None and need is not None
        out.append((t, "short_history" if short else "other", bars, need))
    return out


_K2_TEXT = ("Your manual stops couldn't be read, so stop breaches were checked against the "
            "automatic stops only. Every sale at a crossed automatic stop stands: the stop in "
            "force is never below the automatic one. No decision on a sale at or near a manual "
            "stop above the automatic one: if one has been crossed, no card shows. A raise-stop "
            "call is measured from the automatic stop: where your manual stop is already higher, "
            "keep yours. This clears when 🏠 Home reads your manual stops again (refresh 🏠 Home).")


def _manual_stops_item(rows):
    """K2. The unread manual stops: stop breaches were judged against the automatic stops only.
    The no-stop names (`rows`, K3's) fold into this one item's text (one input, one count)."""
    text = _K2_TEXT
    names = [r[0] for r in rows]
    if names:
        one = len(names) == 1
        text += (f" {_join(names)} {'has' if one else 'have'} no automatic stop, so "
                 f"{'it' if one else 'they'} had no stop check at all.")
    return {"kind": KIND_MANUAL_STOPS, "short": "stop check couldn't fully run", "text": text}


def _no_stop_item(rows):
    """K3. Holdings with no stop at all: no stop breach can be flagged for them. None without rows."""
    if not rows:
        return None
    if len(rows) == 1:
        t, why, bars, need = rows[0]
        if why == "short_history":
            sess = f"{bars} completed session{'' if bars == 1 else 's'}"
            lead = (f"{t} has no stop: only {sess} of price history ({need} needed), so no stop "
                    "breach can be flagged for it.")
        else:
            lead = (f"{t} has no stop: no automatic stop could be built, so no stop breach can be "
                    "flagged for it.")
        return {"kind": KIND_NO_STOP, "short": f"{t} has no stop",
                "text": lead + " Set your own stop on 🏠 Home or at your broker."}
    parts = [(f"{t} ({bars} of {need} sessions)" if why == "short_history"
              else f"{t} (no automatic stop could be built)")
             for t, why, bars, need in rows]
    return {"kind": KIND_NO_STOP, "short": f"{len(rows)} holdings have no stop",
            "text": (f"{_join(parts)} have no stop, so no stop breach can be flagged for them. "
                     "Set your own stops on 🏠 Home or at your broker.")}


# The chip text the Home catalyst surfaces (TODAY'S CATALYSTS, the UPCOMING CATALYSTS strip) show
# in place of an empty list when the calendar couldn't be read.
MACRO_CALENDAR_UNREAD_CHIP = "Macro calendar couldn't be read"
_K6_TEXT = ("The macro-event calendar couldn't be read this run, so no pre-event trim or macro "
            "sell call is decided today. This clears when the calendar reads again.")


def _macro_unread_item(si):
    """K6 (R7 C1, MacroTrimUnread): the macro-event calendar couldn't be read, so the Brief's
    pre-event trim and macro cards couldn't be built. Only `si["macro_unread"] is True` says it
    (a Brief memoised before the key existed, or a caller that doesn't wire it, says nothing)."""
    if si.get("macro_unread") is not True:
        return None
    return {"kind": KIND_MACRO_UNREAD, "short": "macro calendar couldn't be read", "text": _K6_TEXT}


def _sell_input_items(si, owned=None) -> list:
    """K1, then K2 or K3 (never both: K3's names fold into K2), then K6, then K7, from the Brief's
    `sell_inputs` dict. [] when `si` isn't a dict (not wired). K7 (S1, WithheldCompositeSellUnchecked):
    a held name whose composite score is withheld by a data OUTAGE has no Sell-signal decision; a name
    withheld only for a short price history is a known state and says nothing here (the Act Today
    line from `withheld_sell_check` covers it). An absent `composite_withheld` says nothing; a published
    None (the read was unreadable) is a failed check and steps the header down. `owned` (tickers that
    already own an active Act Today card) are left out of K7's names: the card is their decision."""
    if not isinstance(si, dict):
        return []
    out = []
    k1, unpriced = _unpriced_item(si)
    if k1 is not None:
        out.append(k1)
    rows = _stopless_rows(si.get("stopless"), unpriced)      # K3 leaves out every K1 ticker
    if si.get("manual_stops_unread") is True:
        out.append(_manual_stops_item(rows))
    else:
        k3 = _no_stop_item(rows)
        if k3 is not None:
            out.append(k3)
    k6 = _macro_unread_item(si)
    if k6 is not None:
        out.append(k6)
    if "composite_withheld" in si:          # absent = a Brief that didn't wire it: says nothing
        k7 = withheld_sell_check.outage_item(si["composite_withheld"], owned=owned)
        if k7 is not None:
            out.append(k7)
    return out


def _det_benchmark_item(si):
    """K5: the 6-month S&P 500 history behind the deterioration exits is old (a "read old data"
    item). None unless `si["spy_6mo_stale"]` is a usable `benchmark_age.frame_age` result."""
    if not isinstance(si, dict):
        return None
    text = benchmark_age.exit_note(si.get("spy_6mo_stale"))
    if text is None:
        return None
    return {"kind": KIND_DET_BENCHMARK, "short": "exit check read old S&P 500 data", "text": text}


def _premortem_item():
    return {"kind": KIND_PREMORTEM, "short": "pre-commitment check couldn't run",
            "text": ("The trade journal couldn't be read, so the exit commitments you wrote at "
                     "each buy (the Pre-Mortem triggers) weren't checked today: one that fired "
                     "would show no card. The automatic stops couldn't be checked against your "
                     "buys either: each holding's stop stays at or above yesterday's saved stop "
                     "where that still applies, otherwise a simpler stop from the last close; one "
                     "with no usable price history has none (listed separately). No decision on "
                     "your Pre-Mortem exit commitments today; refresh the page to re-read the "
                     "journal.")}


def items(daily_brief, owned=None):
    """[{"kind", "short", "text"}] of the sell checks that couldn't fully run (or read old data),
    in the order holding_unpriced, manual_stops_unread / no_stop, macro_unread, composite_withheld
    (an outage-withheld composite, S1), deterioration_depth_only /
    deterioration_benchmark_stale, risk_off, benchmark_stale, premortem_unread. A stale VIX / S&P 500
    leg is worded INSIDE the risk_off item's text when that item exists (dropped or kept); it gets
    its own benchmark_stale item only when a kept (tripped) leg produced de-risk trims
    (the Brief's `risk_off_armed`) and there is no risk_off item. The first three kinds and K5
    read the Brief's `sell_inputs` (missing / None = not wired: nothing is said); premortem_unread
    reads the Brief's `premortem_unread` (True only). [] when the Brief lists none; None
    when `daily_brief` is not a dict (no Brief to read: the caller's own offline /
    not-built wording applies, never an all-clear from here). `owned` (tickers that already own an
    active Act Today card; None drops nothing) is passed only to the composite_withheld item: a name
    with its own card is not also named in a "no decision" notice."""
    try:
        if not isinstance(daily_brief, dict):
            return None
        out = []
        si = daily_brief.get("sell_inputs")
        out.extend(_sell_input_items(si, owned=owned))
        basis = daily_brief.get("deterioration_basis")
        if basis == "depth_only":
            out.append({"kind": KIND_DETERIORATION, "short": DEPTH_ONLY_SHORT,
                        "text": _depth_only_text()})
        elif basis == "full":
            k5 = _det_benchmark_item(si)         # never alongside depth-only: one count
            if k5 is not None:
                out.append(k5)
        ro = _risk_off_item(daily_brief.get("risk_off_unchecked"))
        dropped, kept = benchmark_age.split(daily_brief.get("benchmark_stale"))
        if ro is not None:
            # The de-risk check's own item is the one place a stale benchmark leg is worded: a
            # DROPPED clear leg is exactly why a leg reads unread, and a KEPT tripped leg is why
            # the regime armed (so a beta-unmeasured disclosure exists). The note joins its text
            # (short unchanged), so the header never counts one sell check twice. No de-risk trim
            # card exists beside this item, so a kept leg's sentence says only that its reading counts.
            note = benchmark_age.note(dropped + kept, icon=False, trims_armed=False)
            if note:
                ro = {**ro, "text": ro["text"] + " " + note}
            out.append(ro)
        elif kept and daily_brief.get("risk_off_armed") is True:
            # No risk_off disclosure, but the check ran and produced trims on an old bar: its own
            # item. A calm book (no trim exists) and a Brief memoised before the key existed say
            # nothing; a dropped leg with no risk_off item impaired no sell check.
            bm = _benchmark_item(kept)
            if bm is not None:
                out.append(bm)
        if daily_brief.get("premortem_unread") is True:
            out.append(_premortem_item())
        return out
    except Exception:
        return None


def _clean(its) -> list:
    """The usable items of `its` (dicts with a short and a text); [] for anything else."""
    if not isinstance(its, (list, tuple)):
        return []
    return [i for i in its if isinstance(i, dict)
            and isinstance(i.get("short"), str) and isinstance(i.get("text"), str)]


def _is_stale(item) -> bool:
    return item.get("kind") in STALE_KINDS


def header_short(its):
    """One item: its short. Two or more, all "couldn't run": "N sell checks couldn't fully run";
    all "read old data" (STALE_KINDS): "N sell checks read old data"; a mix: "U sell check(s)
    couldn't fully run, K read old data". None when there is nothing to say."""
    good = _clean(its)
    if not good:
        return None
    if len(good) == 1:
        return good[0]["short"]
    stale = sum(1 for i in good if _is_stale(i))
    if stale == 0:
        return _MANY_SHORT.format(n=len(good))
    if stale == len(good):
        return _MANY_STALE_SHORT.format(n=stale)
    unrun = len(good) - stale
    return _MIXED_SHORT.format(u=unrun, us="" if unrun == 1 else "s", k=stale)


def snapshot_phrase(its) -> str:
    """"couldn't run", or "couldn't run or read old data" when a STALE_KINDS item is in play:
    the one phrase the AI snapshot's empty Act Today text and its block title share."""
    return _PHRASE_STALE if any(_is_stale(i) for i in _clean(its)) else _PHRASE


def heading(its):
    """`header_short` with a capital first letter (a sentence start), or None."""
    short = header_short(its)
    if not short:
        return None
    return short[0].upper() + short[1:]


# A single item whose short already starts with its subject ("ANT has no stop", "ANT couldn't be
# checked", "2 holdings couldn't be checked") reads without a leading "the". The unconfirmed K1
# ("holding check couldn't be confirmed") is a check name and keeps it.
_BARE_SHORT_KINDS = frozenset({KIND_UNPRICED, KIND_NO_STOP})


def _says(short: str, n: int, kind=None) -> str:
    """"the exit check couldn't fully run" for one item; "ANT has no stop" for a K1 / K3 short
    (no "the"); "2 sell checks ..." for more."""
    if n != 1 or (kind in _BARE_SHORT_KINDS and short != UNPRICED_NOT_CONFIRMED_SHORT):
        return short
    return f"the {short}"


def _brief_says(its) -> str:
    """"the exit check couldn't fully run" / "ANT has no stop" / "2 sell checks couldn't fully
    run": the one phrase the Signals headline and its no-alerts line share. "" with nothing to
    say."""
    short = header_short(its)
    if not short:
        return ""
    good = _clean(its)
    return _says(short, len(good), good[0].get("kind") if len(good) == 1 else None)


def warning_lines(its) -> list:
    """Home's st.warning lines under the Act Today header: one per item."""
    return ["⚠️ " + i["text"] for i in _clean(its)]


def summary_lines(its, has_act) -> list:
    """The Summary page's st.warning lines. With an Act item each is the plain
    warning; without one the first says "No trade calls today, but this is not an
    all-clear: " (a risk-off-only day reads byte-identical to before C4a)."""
    lines = warning_lines(its)
    if lines and not has_act:
        first = _clean(its)[0]["text"]
        lines[0] = "⚠️ " + _NO_TRADE + first
    return lines


def no_trade_caption(its):
    """Home's caption under the header on a day with no trade call, or None."""
    short = header_short(its)
    if short is None:
        return None
    return f"{_NO_TRADE}{_brief_says(its)} (see above)."


def signals_head(head, its, brief_state):
    """The 📡 Signals headline, stepped down when a sell check couldn't run.

    A green "clear" headline becomes {"kind": "unchecked", ...} (the caller renders
    it amber) only when the Brief was built ("ok") and lists at least one item. Act,
    attention, resolved, offline and every other headline pass through untouched
    (the same object)."""
    try:
        if not isinstance(head, dict) or head.get("kind") != "clear" or brief_state != "ok":
            return head
        short = header_short(its)
        if short is None:
            return head
        text = ("⚠️ No signal-driven actions, but this is not an all-clear: today's Brief "
                f"says {_brief_says(its)} (see 🏠 Home).")
        return {"kind": "unchecked", "text": text, "note": head.get("note")}
    except Exception:
        return head


_NO_ALERTS_NEUTRAL = ("No active alerts from today's signals; see the amber line above for "
                      "the sell checks that couldn't run.")
_NO_ALERTS_NEUTRAL_STALE = ("No active alerts from today's signals; see the amber line above for "
                            "the sell checks that couldn't fully run or read old data.")
_NO_ALERTS_SELF = ("No active alerts from today's signals, but this is not an all-clear: "
                   "today's Brief says {says} (see 🏠 Home).")


def no_alerts_note(base_note, its, head_kind) -> dict:
    """{"text", "tone"} for 📡 Signals' no-alerts line (3C C6).

    `base_note` = `act_sell_mention.signals_no_alerts_note(...)`, a (kind, text) tuple
    with kind "success" (the green "within normal parameters" all-clear) or "info" (a
    live Act Today sell). `head_kind` = the Signals headline's kind AFTER `signals_head`.
    With usable `its` the green line steps down to a neutral one (tone "neutral"):

    * head kind "unchecked": the amber headline is drawn above, so the line points at it;
    * any other kind (incl. None / unknown; e.g. "none" on a day with a sized add, which
      draws no headline): a self-contained line that says the check itself, worded from
      the same phrase `signals_head` uses.

    Every other case returns the base note unchanged: tone "success" for the green one
    with no usable items, "info" for the Act Today sell line (already not green, and it
    names the sell). A base_note that isn't a (kind, text) pair never raises: a string
    is returned as the green note, anything else as empty text."""
    try:
        kind, text = base_note
    except Exception:
        return {"text": base_note if isinstance(base_note, str) else "", "tone": "success"}
    tone = "info" if kind == "info" else "success"
    if tone == "success" and _clean(its):
        if head_kind == "unchecked":
            stale = any(_is_stale(i) for i in _clean(its))
            return {"text": _NO_ALERTS_NEUTRAL_STALE if stale else _NO_ALERTS_NEUTRAL,
                    "tone": "neutral"}
        return {"text": _NO_ALERTS_SELF.format(says=_brief_says(its)), "tone": "neutral"}
    return {"text": text, "tone": tone}


def texts(its) -> list:
    """The item texts, in order (the AI snapshot card's list); [] for None / nothing."""
    return [i["text"] for i in _clean(its)]


def snapshot_lines(its) -> list:
    """The AI snapshot prompt block: a header line then "- {text}" per item; [] when
    nothing couldn't run."""
    good = texts(its)
    if not good:
        return []
    head = _SNAPSHOT_HEAD_STALE if any(_is_stale(i) for i in _clean(its)) else _SNAPSHOT_HEAD
    return [head] + ["- " + t for t in good]

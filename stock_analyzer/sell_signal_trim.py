"""Gate module: the composite Sell signal is ONE decision, a sized trim, and a Strong Sell
inside the earnings window is a full exit (row SellSignalEitherOr, owner 2026-12-22).

Before this module the same Sell signal said "Reduce or exit" on 🏠 Act Today (no size) and
"EXIT" or "REDUCE" on the Pre-Earnings Playbook (two voices, two sizes). Now:

  Strong Sell (score < COMPOSITE_SELL) in the earnings window  -> "Sell all m shares" (kind
                                          `sell_signal_exit`), never netted against earlier sales
  Sell (COMPOSITE_SELL <= score < COMPOSITE_HOLD) in the window -> the EARNINGS_WEAK_TRIM_PCT trim
  anything else (out of the window, an unconfirmed date)       -> the SELL_SIGNAL_TRIM_PCT trim
  report state MAYBE (the report may already be out): the SELL_SIGNAL_TRIM_PCT trim now plus a
                                          conditional clause ("If it hasn't reported yet, ...")

The trim is a sized, netted trim (`fixed_trim_pace.net`, anchored on the last material buy,
`bundle["peak_since"]`): a sale since that buy counts, the rest is asked for, a covered trim is
a done line. A sub-share trim or an unreadable share count builds no card and says so in a
visible line (`SUBSHARE_KEY`); nothing is dropped silently.

  read_view(held_data, today, now_et) -> {TICKER: entry} | None
        per held name: days, iso, resolved_state, report (`trim_sizing.day0_report_state`),
        anchor. Pure: the caller supplies the clock (the build passes `now_et or now_et()`).
  full_exit_window(view_entry) -> bool | None   Act Today's own full-exit window test for one view
        entry (in the earnings window and not MAYBE; None = unread or unconfirmed date)
  bucket(score) -> "strong" | "sell"      a non-finite score is never a Strong Sell
  decide(ticker, row, view_entry, ctx, now_et) -> dict   {mode: exit | trim | rest | done |
        done_unknown | subshare | unread_count, ...}; records a done entry on `ctx`
  build_card(ticker, row, decision, *, cond_stop, stop_usable, now_et) -> dict | None
  done_text(ctx, other_sale=(), conditional=()) -> list[str] | None   the Brief's `sell_signal_done`
        lines, one per done name (None = couldn't be built)
  outcome(decision, card) -> dict         one Sell name's entry of the Brief's `sell_signal_outcomes`
  card_sale_shares(item) -> int | None    the shares a Sell-signal card commits to selling
  playbook_relay(ticker, signal, cover, view_state, outcomes=None) -> dict   the Playbook's relay of the Act
        Today call (fails closed: it never shows a sale of its own)
  memo_term(held_data, port_df) -> tuple  the part of Home's synth memo key this decision reads

An unconfirmed earnings date (no read at all, or a failed read) is never an exit and never the
50% trim: it is the 25% trim plus a "no pre-report sale is decided" clause. Pure: no streamlit,
no I/O, never raises, inputs never mutated. No `$`, `**` or HTML in any produced text. Every
percent comes from `constants`.
"""
from __future__ import annotations

import math
from datetime import date

from stock_analyzer import act_window as _act_window
from stock_analyzer import fixed_trim_pace as _ftp
from stock_analyzer import fixed_trim_session as _fts
from stock_analyzer import report_window as _rw
from stock_analyzer import risk_off_session as _ros
from stock_analyzer import sell_card_owner
from stock_analyzer import trim_sizing as _ts
from stock_analyzer.constants import (
    COMPOSITE_SELL,
    EARNINGS_WEAK_TRIM_PCT,
    SELL_SIGNAL_TRIM_PCT,
)
from stock_analyzer.score_text import composite_score_text
from stock_analyzer.text_fmt import share_word

KIND_TRIM = "sell_signal"
KIND_EXIT = "sell_signal_exit"
REPORT_EXIT_KEY = "report_exit_if_unreported"    # the conditional "sell all m" (Strong Sell, MAYBE)
REPORT_TRIM_KEY = "report_trim_if_unreported"    # the conditional "sell k more" (Sell, MAYBE)
FOLD_TAIL_KEY = "fold_tail"                      # {cond, su_clause, rider, trigger_swap}: what a grown card re-says (B-F)
DONE_KEY = "sell_signal_done"                    # Brief key: list[str] done lines
SUBSHARE_KEY = "sell_signal_subshare"            # Brief key: list[str] no-card lines

MODE_EXIT = "exit"
MODE_TRIM = "trim"
MODE_REST = "rest"
MODE_DONE = "done"
MODE_DONE_UNKNOWN = "done_unknown"
MODE_SUBSHARE = "subshare"
MODE_UNREAD = "unread_count"

_STRONG = "strong"
_SELL = "sell"

_WHY_FMT = "Composite score {s}/100 in the Sell zone. P&L {p:+.1f}%, weight {w:.1f}%."
_UNREAD_LINE = ("No decision on {t}'s Sell signal: its share count couldn't be read, so no trim "
                "is sized (fix it in 📒 Trade Journal or 💰 Account → Broker Sync).")
_ERROR_LINE = ("No decision on {t}'s Sell signal: the check couldn't run today, so no trim is "
               "decided.")
_NOCARD_LINE = "No decision on {t}'s Sell signal: its Act Today card couldn't be built."
_SUBSHARE_LINE = ("No Sell-signal trim on {t}: {pct:.0f}% of its {m} {sw} is under one whole "
                  "share, so it holds.")
_SUBSHARE_COND_LINE = ("No Sell-signal trim on {t}: {pct:.0f}% of its {m} {sw} is under one whole "
                       "share. Its Act Today card says what to do before its report.")
_CARD_SAYS = _ros.CARD_SAYS    # the ONE pointer sentence (risk_off_session), shared by every done / hold line
_SU_CLAUSE = (" {t}'s next earnings date couldn't be read, so no pre-report sale is decided; "
              "this trim is today's call.")
_EXIT_TRIGGER = ("A Strong Sell is not held through its report. If any of it is still held "
                 "after the report and it still reads Sell, the rule is the {pct:.0f}% trim.")
_REST_STAYS = ("The rest stays under its held stop: a close below it is a full exit at the "
               "next open.")


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _f0(v) -> float:
    x = _num(v)
    return x if x is not None else 0.0


def _sh(n) -> str:
    return _ts.fmt_shares(n)


def _valid_n(v):
    """A whole-share count >= 1 as an int, else None."""
    x = _num(v)
    if x is None or x < 1 or x != int(x):
        return None
    return int(x)


# ── the per-name view ────────────────────────────────────────────────────────────────────

def read_view(held_data, today, now_et):
    """{TICKER: {"days", "iso", "resolved_state", "report", "anchor"}} for every held name, or
    None on any failure (every name then reads unconfirmed: trim only, never an exit). One
    earnings source: `bundle["earnings"]` / `earnings_resolved` (not `earnings_days_by_ticker`,
    which drops OUT / CLOSED names). `report` is the report-day state, None with no clock."""
    try:
        out: dict = {}
        for t, data in (held_data or {}).items():
            d = data if isinstance(data, dict) else {}
            iso = d.get("earnings")
            days = _ts.days_to_earnings(iso, today)
            res = d.get("earnings_resolved")
            out[_norm(t)] = {
                "days": days,
                "iso": iso,
                "resolved_state": res.get("state") if isinstance(res, dict) else None,
                "report": _ts.day0_report_state(d, iso, days, now_et),
                "anchor": d.get("peak_since"),
            }
        return out
    except Exception:  # noqa: BLE001
        return None


def view_states(view) -> dict:
    """{TICKER: report_window state} for the names whose report state is read (the Playbook
    relay's MAYBE test). {} on a None / unreadable view."""
    out: dict = {}
    try:
        for t, e in (view or {}).items():
            rw = e.get("report") if isinstance(e, dict) else None
            if isinstance(rw, dict) and rw.get("state"):
                out[t] = rw["state"]
    except Exception:  # noqa: BLE001
        return {}
    return out


def full_exit_window(view_entry) -> "bool | None":
    """Act Today's full-exit condition for one `read_view` entry: True when the name is in the earnings
    window and not in the MAYBE report state (the `_window` test `_decide` reads for its sell-all and
    in-window trims), False when it is known outside the window (including an entry with no earnings
    date: no window is known) or MAYBE, None only when the entry isn't a dict or its date read failed
    (unconfirmed: Act Today never exits on it). Never raises."""
    try:
        if not isinstance(view_entry, dict):
            return None
        in_win, maybe, unconfirmed = _window(view_entry)[:3]
        if unconfirmed:
            return None
        return bool(in_win and not maybe)
    except Exception:  # noqa: BLE001
        return None


def bucket(score) -> str:
    """"strong" only for a finite score below COMPOSITE_SELL; everything else (30-44, NaN,
    None, an unreadable value) is "sell", so a non-finite score can never produce an exit."""
    x = _num(score)
    return _STRONG if (x is not None and x < COMPOSITE_SELL) else _SELL


# ── the decision ─────────────────────────────────────────────────────────────────────────

def _window(view_entry):
    """(in_window, maybe, unconfirmed, report_state_dict, days, iso) for one name."""
    if not isinstance(view_entry, dict):
        return False, False, True, None, None, None
    rw = view_entry.get("report")
    rw = rw if isinstance(rw, dict) else None
    st = rw.get("state") if rw else None
    days = view_entry.get("days")
    unconfirmed = view_entry.get("resolved_state") == "failed"
    in_win = (not unconfirmed and _ts.in_earnings_window(days)
              and (st is None or st in _rw.PRE_REPORT_APPLIES))
    return in_win, (in_win and st == _rw.MAYBE), unconfirmed, rw, days, view_entry.get("iso")


def _leg(ctx, t, m, pct, anchor):
    """(net result, whole shares this leg still sells) for one percent. DONE and DONE_UNKNOWN
    count 0; a fresh or unread leg is the floored percent of `m`."""
    r = _ftp.net(ctx, t, m, pct, anchor, _fts.KIND_SELL_SIGNAL)
    s = r.get("state")
    if s == _fts.REST:
        n = _valid_n(r.get("trim_shares")) or 0
    elif s in (_fts.FRESH, _fts.UNREAD):
        n = _ts.fraction_trim_shares(m, pct)
    else:
        n = 0
    return r, n


def _sold_today(ctx, t):
    """Shares logged as sold in the build's sale window for `t` (> 0), else None (nothing sold,
    an unreadable count, an unread journal or no ctx)."""
    try:
        if not isinstance(ctx, _fts.Ctx) or not ctx.wired or ctx.unread:
            return None
        sold = ctx.sold
        if not isinstance(sold, dict):
            return None
        s = _num(sold.get(t))
        return s if (s is not None and s > 0) else None
    except Exception:  # noqa: BLE001
        return None


def decide(ticker, row, view_entry, ctx, now_et) -> dict:
    """One Sell name's decision. Never raises (an error is `unread_count`: no card, said out
    loud). Records a done entry on `ctx` when the trim is already covered."""
    t = _norm(ticker)
    try:
        return _decide(t, row, view_entry, ctx)
    except Exception:  # noqa: BLE001
        return {"mode": MODE_UNREAD, "ticker": t, "line": _ERROR_LINE.format(t=t)}


def _decide(t, row, view_entry, ctx) -> dict:
    m = _ts.exact_shares(row)
    if not (isinstance(m, (int, float)) and math.isfinite(m) and m > 0):
        return {"mode": MODE_UNREAD, "ticker": t, "line": _UNREAD_LINE.format(t=t)}
    bk = bucket(row.get("Score"))
    in_win, maybe, unconfirmed, rw, days, iso = _window(view_entry)
    out = {"ticker": t, "m": m, "bucket": bk, "in_window": in_win, "maybe": maybe,
           "unconfirmed": unconfirmed, "report": rw, "days": days, "iso": iso,
           "ahead": bool(rw.get("ahead")) if rw else False, "cond": None, "line": None}
    if in_win and bk == _STRONG and not maybe:
        sold = _sold_today(ctx, t)
        out.update(mode=MODE_EXIT, pct=100.0, sold=sold,
                   when=(ctx.when if isinstance(ctx, _fts.Ctx) else _ros.TODAY))
        return out

    win50 = in_win and bk == _SELL and not maybe
    pct = EARNINGS_WEAK_TRIM_PCT if win50 else SELL_SIGNAL_TRIM_PCT
    anchor = view_entry.get("anchor") if isinstance(view_entry, dict) else None
    r, n = _leg(ctx, t, m, pct, anchor)
    state = r.get("state")
    out.update(win50=win50, pct=pct, n=n, when=r.get("when"), sold=r.get("sold"),
               rider=r.get("rider"), last_sold_on=r.get("last_sold_on"))
    if maybe:
        if bk == _STRONG:
            out["cond"] = {"kind": "exit", "shares": m}
        else:
            n50 = _leg(ctx, t, m, EARNINGS_WEAK_TRIM_PCT, anchor)[1]
            k = n50 - n
            if k >= 1:
                out["cond"] = {"kind": "trim", "shares": k}

    if state in (_fts.DONE, _fts.DONE_UNKNOWN):
        out["mode"] = MODE_DONE if state == _fts.DONE else MODE_DONE_UNKNOWN
        if isinstance(ctx, _fts.Ctx):
            w = r.get("when")
            ctx.record(_fts.KIND_SELL_SIGNAL, t, r.get("sold"), pct,
                       when=(w if w != ctx.when else None),
                       last_sold_on=r.get("last_sold_on"))
        return out
    if n < 1:
        out["mode"] = MODE_SUBSHARE
        out["line"] = (_SUBSHARE_COND_LINE if out["cond"] else _SUBSHARE_LINE).format(
            t=t, pct=pct, m=_sh(m), sw=share_word(m))
        return out
    out["mode"] = MODE_REST if state == _fts.REST else MODE_TRIM
    if state == _fts.UNREAD and not out["rider"]:
        out["rider"] = _fts.unread_rider(t, ctx.when if isinstance(ctx, _fts.Ctx) else _ros.TODAY)
    return out


# ── the card ─────────────────────────────────────────────────────────────────────────────

def _deadline(d, now_et) -> str:
    rw = d.get("report")
    if rw and rw.get("state") in (_rw.OPEN, _rw.MAYBE):
        return _rw.deadline_text(rw)
    return _act_window.act_by_phrase(now_et)


def _reports(d) -> str:
    days, iso = d.get("days"), d.get("iso")
    if days == 0:
        return "reports today"
    try:
        when = _ros._fmt_date(date.fromisoformat(str(iso)[:10]))
    except Exception:  # noqa: BLE001
        return f"reports in {days}d"
    return f"reports in {days}d ({when})"


def _more(d) -> bool:
    """True when the conditional "sell k" leg is "k MORE": a sale (or a definite trim today)
    already counts toward the pre-report trim. False only for a decision that sold nothing."""
    nothing_sold = (d.get("n", 0) < 1 and not d.get("sold")
                    and d.get("mode") != MODE_DONE_UNKNOWN)
    return not nothing_sold


def clause_text(kind, shares, *, deadline, ahead, by, more) -> str:
    """The MAYBE conditional sentence (leading space) for one conditional leg: `kind` "exit"
    (sell all `shares`) or "trim" (sell `shares`, "more" when `more`). `deadline` is the
    report-day phrase, `by` the next act-by phrase (said instead when `ahead`: the report is a
    later session). Pure; `_clause` and `fold_conditional` both build the sentence here."""
    if kind == "exit":
        # shares None: the same card already sells part of it, so no count ("sell all of it")
        what = ("sell all of it" if shares is None
                else f"sell all {_sh(shares)} {share_word(shares)}")
        why = "a Strong Sell is not held through its report."
    else:
        mo = "more " if more else ""
        what = f"sell {_sh(shares)} {mo}{share_word(shares)}"
        why = f"the pre-report trim is {EARNINGS_WEAK_TRIM_PCT:.0f}%."
    if ahead:
        # the report is a later session: say WHEN (the next open), never "before the report"
        return f" {what[:1].upper()}{what[1:]} {by}, if it hasn't reported by then: {why}"
    return f" If it hasn't reported yet, {what} {deadline}: {why}"


def _clause(d, now_et) -> str:
    """The MAYBE conditional sentence (leading space), "" when there is none."""
    cond = d.get("cond")
    if not cond:
        return ""
    return clause_text(cond["kind"], cond["shares"], deadline=_deadline(d, now_et),
                       ahead=d.get("ahead"), by=_act_window.act_by_phrase(now_et),
                       more=_more(d))


def _why(row) -> str:
    return _WHY_FMT.format(s=composite_score_text(_num(row.get("Score"))),
                           p=_f0(row.get("P&L (%)")), w=_f0(row.get("Weight (%)")))


def build_card(ticker, row, decision, *, cond_stop, stop_usable, now_et):
    """The Act Today card for one decision, or None (done, sub-share and unreadable-count
    names, and a covered name with no conditional leg, build no card). Never raises."""
    try:
        return _build_card(_norm(ticker), row, decision, bool(cond_stop), bool(stop_usable),
                           now_et)
    except Exception:  # noqa: BLE001
        return None


def _base(t, row):
    return {"priority": "high", "icon": "📉", "ticker": row.get("Ticker", t),
            "why": _why(row), "weight": _num(row.get("Weight (%)")),
            "pnl_pct": _num(row.get("P&L (%)"))}


def _build_card(t, row, d, cond_stop, stop_usable, now_et):
    mode = d.get("mode")
    by = _act_window.act_by_phrase(now_et)
    if mode == MODE_EXIT:
        m, s = d["m"], d.get("sold")
        reports = _reports(d)
        tail = (f" (you already sold {_sh(s)} {share_word(s)} of {t} {d.get('when')})"
                if s is not None else "")
        card = _base(t, row)
        card.update(
            kind=KIND_EXIT, action="SELL — Sell signal before earnings",
            directive=(f"Sell all {_sh(m)} {share_word(m)} of {t} {_deadline(d, now_et)}: its "
                       f"composite score is in the Strong Sell zone and it {reports}{tail}."),
            trigger=_EXIT_TRIGGER.format(pct=SELL_SIGNAL_TRIM_PCT), shares=m)
        return card

    cond = d.get("cond")
    if mode in (MODE_TRIM, MODE_REST):
        return _definite_card(t, row, d, cond_stop, stop_usable, now_et, by)
    if mode in (MODE_DONE, MODE_DONE_UNKNOWN, MODE_SUBSHARE) and cond:
        card = _base(t, row)
        key = REPORT_EXIT_KEY if cond["kind"] == "exit" else REPORT_TRIM_KEY
        card.update(
            kind=KIND_TRIM,
            # a conditional Strong Sell exit is a SELL (the label of the definite exit card), a
            # conditional "sell k more" is a TRIM; routing reads `kind`, never this text
            action=("SELL — Sell signal before earnings" if cond["kind"] == "exit"
                    else "TRIM — Sell signal before earnings"),
            directive=_clause(d, now_et).strip(),
            trigger=(f"If it has already reported, this "
                     f"{'sale' if cond['kind'] == 'exit' else 'trim'} no longer applies."),
            trim_shares=0, trim_pct=d.get("pct"), report_conditional=True,
            # what `fold_conditional` needs to re-say the leg on a deterioration TRIM card
            sell_signal_cond={"kind": cond["kind"], "shares": cond["shares"],
                              "deadline": _deadline(d, now_et), "ahead": bool(d.get("ahead")),
                              "by": by, "more": _more(d)},
            **{key: {"shares": cond["shares"], "deadline": _deadline(d, now_et)}})
        return card
    return None


def _definite_card(t, row, d, cond_stop, stop_usable, now_et, by):
    m, n, pct = d["m"], d["n"], d["pct"]
    win50, maybe = d.get("win50"), d.get("maybe")
    dl = _deadline(d, now_et)
    reports = _reports(d)
    if d["mode"] == MODE_REST:
        s = d.get("sold")
        # in the window the REST card says WHEN like the fresh 50% card (lead decision)
        at = f" {dl}" if win50 else ""
        directive = (f"Trim {_sh(n)} more {share_word(n)} of {t}{at}: the rest of its {pct:.0f}% "
                     f"Sell-signal trim (you already sold {_sh(s)} {share_word(s)} of {t} "
                     f"{d.get('when')}).")
        if win50:
            directive += f" It {reports}."
    elif win50:
        directive = (f"Trim {_sh(n)} of {_sh(m)} {share_word(m)} of {t} {dl}: its composite "
                     f"score is in the Sell zone and it {reports}.")
    else:
        directive = (f"Trim {_sh(n)} of {_sh(m)} {share_word(m)} of {t}: its composite score "
                     "is in the Sell zone.")
    # the size-free text a fold with a larger same-name Review trim starts from
    folded = (f"Trim {t} {dl}: its composite score is in the Sell zone and it {reports}."
              if win50 else f"Trim {t}: its composite score is in the Sell zone.")
    extra = ""
    cond_spec = su_clause = None
    if maybe:
        extra += _clause(d, now_et)
        c0 = d.get("cond")
        if c0:
            # B-F: the leg as built for THIS card's n, so a fold that grows the card re-bases it
            cond_spec = {"kind": c0["kind"], "shares": c0["shares"], "deadline": dl,
                         "ahead": bool(d.get("ahead")), "by": by, "more": _more(d), "n": n}
    elif d.get("unconfirmed"):
        su_clause = _SU_CLAUSE.format(t=t)
        extra += su_clause
    rider = d.get("rider")
    if rider:
        extra += f" {rider}"
    sell = f"Sell {by}."
    trigger_swap = None
    if cond_stop or not stop_usable:
        trigger = sell
    elif maybe:
        trigger = f"{sell} If it has already reported, {_REST_STAYS[:1].lower()}{_REST_STAYS[1:]}"
        # B-F: a fold that grows the card past the pre-report target drops the leg, and the
        # "if it has already reported" variant then says the plain trigger (`apply_payload`)
        trigger_swap = {"maybe": trigger, "plain": f"{sell} {_REST_STAYS}"}
    else:
        trigger = f"{sell} {_REST_STAYS}"
    card = _base(t, row)
    card.update(kind=KIND_TRIM,
                action=("TRIM — Sell signal before earnings" if win50 else "TRIM — Sell signal"),
                directive=directive + extra, trigger=trigger, trim_shares=n, trim_pct=pct)
    # B-F (CondClauseNotRebased): the size-free text WITHOUT the clause / rider; they ride in
    # `fold_tail`, which `act_trim_fold.apply_payload` re-bases when a larger trim grows the card.
    # The unfolded `directive` above is unchanged.
    card["directive_folded"] = folded
    card[FOLD_TAIL_KEY] = {"cond": cond_spec, "su_clause": su_clause, "rider": rider or None,
                           "trigger_swap": trigger_swap}
    cond = d.get("cond")
    if cond:
        key = REPORT_EXIT_KEY if cond["kind"] == "exit" else REPORT_TRIM_KEY
        card[key] = {"shares": cond["shares"], "deadline": _deadline(d, now_et)}
    if rider:
        card[_fts.RIDER_KEY] = rider
    return card


def stop_usable(row) -> bool:
    """True when the row carries a positive finite held stop (the card's "rest stays under its
    held stop" sentence is true only then)."""
    x = _num(row.get("Stop")) if hasattr(row, "get") else None
    return x is not None and x > 0


# ── the Brief keys and the log button ────────────────────────────────────────────────────

def done_text(ctx, other_sale=(), conditional=()):
    """The Sell-signal "no further trim" lines recorded on `ctx`, one per done name ([] for none /
    no ctx; None when the lines couldn't be built, so a failure never reads as "nothing done").
    A name in `other_sale` (another Act Today sell card on it) says that sale stands, not "Hold
    the rest."; a name in `conditional` (its own conditional-only Sell card) points at that card
    for the rest instead of "Hold the rest." (both are upper-cased for the compare)."""
    try:
        if not isinstance(ctx, _fts.Ctx):
            return []
        out = []
        for d in ctx.done:
            if not (isinstance(d, dict) and d.get("ticker")
                    and d.get("kind") == _fts.KIND_SELL_SIGNAL):
                continue
            line = _fts.done_text([d], ctx.when, other_sale, kind=_fts.KIND_SELL_SIGNAL,
                                  conditional=conditional)
            if line:
                out.append(line)
        return out
    except Exception:  # noqa: BLE001
        return None


def fold_conditional(det_card, cond_card) -> dict:
    """The deterioration TRIM card with a conditional-only Sell card's leg riding on it (one name,
    one card; `daily_briefing._consolidate_act_today`). A copy, never a mutation. The leg is the
    clause sentence appended to `directive` (and carried structured in `fold_tail`, which
    `act_trim_fold.apply_payload` re-bases if a larger trim grows the card; the size-free
    `directive_folded` is left clause-free) plus the same report key a definite Sell card
    carries. One pre-report sale target, never two stacked: an exit leg is unchanged ("sell all
    m"); a trim leg of k becomes k - d ("sell k - d more") when the card already sells d whole
    shares, and no clause and no key when k - d < 1; an unreadable d keeps k. The conditional
    stop's ("watch the close") sentence, which `conditional_exit.fold` put on the conditional
    card, is carried over once (same `stop_watch` shape, text appended to the `trigger`); a card
    that already has its own `stop_watch` keeps it. Never raises: on any error it returns the
    card unchanged with `sell_signal_fold_error` set, and the consolidation then keeps BOTH
    cards (the one sanctioned two-card case: it fails toward showing every sale)."""
    try:
        c = cond_card["sell_signal_cond"]
        kind, k = c["kind"], c["shares"]
        more = bool(c.get("more"))
        out = dict(det_card)
        sw = cond_card.get("stop_watch")
        if isinstance(sw, dict) and sw.get("text") and "stop_watch" not in out:
            out["stop_watch"] = dict(sw)
            trig = str(out.get("trigger") or "").strip()
            out["trigger"] = f"{trig} {sw['text']}".strip()
        base = 0
        if kind == "trim":
            k = _valid_n(k)
            if k is None:
                raise ValueError("unreadable conditional trim")
            d = _valid_n(det_card.get("trim_shares"))
            if d is not None:
                base = d
                k -= d
                more = True            # the card sells d now: this is "k' more"
                if k < 1:
                    return out         # the card's own trim already meets the pre-report trim
        # an exit leg on this card says "sell all of it" (the card sells d of the m shares itself);
        # the report key keeps m
        clause = clause_text(kind, None if kind == "exit" else k, deadline=c["deadline"],
                             ahead=c["ahead"], by=c["by"], more=more)
        out["directive"] = (det_card.get("directive") or "") + clause
        # B-F: the clause is NOT baked into `directive_folded` (the size-free text a grown card
        # starts from); the leg rides in `fold_tail` with the base d this card sells, so
        # `act_trim_fold.apply_payload` re-bases "more" to (d + k') - D. `directive` is unchanged.
        out[FOLD_TAIL_KEY] = {
            "cond": {"kind": kind, "shares": None if kind == "exit" else k,
                     "deadline": c["deadline"], "ahead": c["ahead"], "by": c["by"],
                     "more": more, "n": base},
            "su_clause": None, "rider": None}
        key = REPORT_EXIT_KEY if kind == "exit" else REPORT_TRIM_KEY
        out[key] = {"shares": k, "deadline": c["deadline"]}
        return out
    except Exception:  # noqa: BLE001
        out = dict(det_card) if isinstance(det_card, dict) else {}
        out["sell_signal_fold_error"] = True
        return out


def nocard_line(ticker) -> str:
    """The visible line for a decided sale whose Act Today card couldn't be built."""
    return _NOCARD_LINE.format(t=_norm(ticker))


def outcome(decision, card) -> dict:
    """One Sell name's outcome for the Brief's `sell_signal_outcomes` (the Playbook relay's
    source): {"mode", "card": None | "definite" | "conditional", "cond", "line"}. `card` is None
    when no Act Today card was built. Pure; a malformed input raises (the caller marks the whole
    map unreadable)."""
    cond = decision.get("cond")
    return {"mode": decision["mode"],
            "card": (None if card is None
                     else "conditional" if _rw.is_conditional_trim(card) else "definite"),
            "cond": ({"kind": cond.get("kind"), "shares": cond.get("shares"),
                      "more": _more(decision)} if isinstance(cond, dict) else None),
            "line": decision.get("line")}


def card_sale_shares(item):
    """The whole shares a Sell-signal Act card commits to selling: the larger of its own
    `trim_shares` and a folded `min_trim`; None when neither is a count (a conditional-only
    card sells nothing definite). Never raises."""
    try:
        if not isinstance(item, dict) or _rw.is_conditional_trim(item):
            return None
        own = _valid_n(item.get("trim_shares"))
        mt = item.get("min_trim")
        fold = _valid_n(mt.get("trim_shares")) if isinstance(mt, dict) else None
        vals = [v for v in (own, fold) if v is not None]
        return max(vals) if vals else None
    except Exception:  # noqa: BLE001
        return None


# ── the Playbook relay ───────────────────────────────────────────────────────────────────

_RELAY_MAYBE_TAIL = (" Its report time today is unknown; the card says what to do if it "
                     "hasn't reported yet.")


def _is_withheld(signal) -> bool:
    try:
        from stock_analyzer.portfolio import WITHHELD_SIGNAL
        return signal == WITHHELD_SIGNAL
    except Exception:  # noqa: BLE001
        return "Withheld" in str(signal)


def _outcome_relay(t, o) -> dict:
    """The relay for a Sell name that has no definite Act Today card, read from the Brief's
    `sell_signal_outcomes` entry for it (a conditional-only card, a covered name, a sub-share
    name, an unreadable count, a failed card build). Same words as the Act Today line."""
    mode, card, cond = o.get("mode"), o.get("card"), o.get("cond")
    if card == "conditional" and isinstance(cond, dict):
        if cond.get("kind") == "exit":
            return {"kind": "conditional", "shares": None, "text": (
                f"If {t} hasn't reported yet, sell all of it before the report: see its "
                "card on 🏠 Act Today.")}
        k = _valid_n(cond.get("shares"))
        if k is not None:
            mo = "more " if cond.get("more", True) else ""
            return {"kind": "conditional", "shares": k, "text": (
                f"If {t} hasn't reported yet, sell {_sh(k)} {mo}{share_word(k)} of it before "
                "the report: see its card on 🏠 Act Today.")}
    if mode == MODE_DONE:
        return {"kind": "hold", "shares": None, "text": (
            f"No further Sell-signal trim on {t}: your sales of it since its last buy cover it "
            "(see 🏠 Act Today).")}
    if mode == MODE_DONE_UNKNOWN:
        return {"kind": "hold", "shares": None, "text": (
            f"No further Sell-signal trim on {t}: you sold it since its last buy (the share "
            "count couldn't be read) (see 🏠 Act Today).")}
    if mode in (MODE_SUBSHARE, MODE_UNREAD) and o.get("line"):
        return {"kind": "hold" if mode == MODE_SUBSHARE else "none", "shares": None,
                "text": o["line"]}
    if mode in (MODE_EXIT, MODE_TRIM, MODE_REST) and card is None:
        return {"kind": "none", "shares": None, "text": _NOCARD_LINE.format(t=t)}
    return {"kind": "none", "shares": None, "text": (
        f"No decision on {t}'s Sell signal: it couldn't be decided today.")}


def playbook_relay(ticker, signal, cover, view_state, outcomes=None, *, withheld_text=None) -> dict:
    """The Playbook row's text for a Sell name: it relays 🏠 Act Today's call and never states a
    sale of its own. Fails closed: a withheld score, an unreadable Act Today (`cover` None) and
    a name with no Sell card each say "No decision". `view_state` is the report_window state
    string (or its dict) for the name; MAYBE appends the unknown-report-time sentence.
    `outcomes` is the Brief's `sell_signal_outcomes` map (None = couldn't be read): for a name
    the cover map doesn't carry it says WHY (a conditional-only card, covered, sub-share).
    `withheld_text` (A6 C8a): a non-empty str is the sentence `stale_withhold.playbook_card`
    states when the book changed after 🏠 Home's last check and this name's sale couldn't be
    read; it is returned as a "withheld" relay after the withheld-score check (a withheld
    composite score still wins). None (the default) is the pre-C8a behaviour.
    Returns {"text", "kind", "shares"}. Never raises."""
    t = _norm(ticker)
    try:
        if _is_withheld(signal):
            return {"kind": "withheld", "shares": None, "text": (
                f"No decision on {t} before its report: its composite score is withheld, so "
                "🏠 Act Today makes no Sell call on it.")}
        if isinstance(withheld_text, str) and withheld_text.strip():
            return {"kind": "withheld", "shares": None, "text": withheld_text}
        if cover is None:
            return {"kind": "offline", "shares": None, "text": (
                f"No decision on {t} before its report: 🏠 Act Today couldn't be read, so its "
                "Sell call can't be shown here.")}
        entry = cover.get(t) if isinstance(cover, dict) else None
        if not isinstance(entry, dict):
            if outcomes is None:
                return {"kind": "offline", "shares": None, "text": (
                    f"No decision on {t} before its report: its Sell-signal call couldn't be "
                    "read, so it can't be shown here.")}
            o = outcomes.get(t) if isinstance(outcomes, dict) else None
            if isinstance(o, dict):
                return _outcome_relay(t, o)
            return {"kind": "none", "shares": None, "text": (
                f"No decision on {t} before its report: 🏠 Act Today has no Sell card on it "
                "today.")}
        st = view_state.get("state") if isinstance(view_state, dict) else view_state
        tail = _RELAY_MAYBE_TAIL if st == _rw.MAYBE else ""
        if entry.get("exit"):
            return {"kind": "exit", "shares": None,
                    "text": f"Sell all of {t}: see its card on 🏠 Act Today.{tail}"}
        n = _valid_n(entry.get("shares"))
        if n is not None:
            return {"kind": "trim", "shares": n, "text": (
                f"Trim {_sh(n)} {share_word(n)} of {t}: see its card on 🏠 Act Today."
                f"{tail}")}
        return {"kind": "trim", "shares": None, "text": (
            f"Trim {t}: see its card on 🏠 Act Today for the size.{tail}")}
    except Exception:  # noqa: BLE001
        return {"kind": "offline", "shares": None, "text": (
            f"No decision on {t} before its report: 🏠 Act Today couldn't be read, so its "
            "Sell call can't be shown here.")}


# ── the memo key ─────────────────────────────────────────────────────────────────────────

def memo_term(held_data, port_df) -> tuple:
    """The part of Home's synth memo key this decision reads: a sorted tuple of (TICKER,
    bucket, earnings iso, timing, resolved state) over the held Sell-signal names, so an
    earnings date that resolves mid-session, a timing stamp or a Strong-Sell crossing moves it.
    ("err",) on any failure. Never raises."""
    try:
        from stock_analyzer import earnings_date as _earnings_date
        rows = []
        held = held_data if isinstance(held_data, dict) else {}
        for _, r in port_df.iterrows():
            if not sell_card_owner.is_sell_signal(r.get("Signal")):
                continue
            t = _norm(r.get("Ticker"))
            d = held.get(t)
            d = d if isinstance(d, dict) else {}
            iso = d.get("earnings")
            res = d.get("earnings_resolved")
            rows.append((t, bucket(r.get("Score")), str(iso), _earnings_date.timing_for(d, iso),
                         str(res.get("state")) if isinstance(res, dict) else "None"))
        return tuple(sorted(rows))
    except Exception:  # noqa: BLE001
        return ("err",)

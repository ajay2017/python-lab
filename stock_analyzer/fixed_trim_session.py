"""Gate module: a trim sized as a fixed percent of the CURRENT position is netted against the
name's logged SELLs in today's sale window (row FixedPctTrimRepeatsAfterLog, C1;
docs/plans/fixed-pct-trim-repeats.md).

The deterioration TRIM card (and its Act-trim fold floor under a Sell) and the stop profit-lock
TRIM_AND_TIGHTEN each propose a fixed percent of whatever is held NOW, so a trim the owner had
already followed was proposed again the same session. `risk_off_session.settle` solved the same
class for the risk-off trim but is card-shaped and runs after the card is built; these sizes are
netted where they are computed, so this module is the decision and `daily_briefing` is wiring.

  read(trades_df, trades_unread, today) -> Ctx
      The ONE sold map for the build (`sold_today.net_shares_sold_between` over
      `risk_off_session.sale_window`), the unread rule, and the `when` word. A Ctx built from no
      journal and no unread flag is not wired: every card is exactly as built before this module.
  net(ctx, ticker, held, pct) -> {state, trim_shares, target, sold}
      FRESH     size as built (not wired, no sale of the name, a sub-share sale, no held count)
      REST      k >= 1 whole shares are left of today's pct% trim: base = held + sold; target =
                floor(base x pct / 100); k = floor(target - sold)
      DONE      none left: no further trim, the name holds
      DONE_UNKNOWN  a sale whose count can't be read: no further trim, said so
      UNREAD    the journal couldn't be read: the card keeps its built size and gets the
                conditional rider (`risk_off_session.unread_rider`)
      Same arithmetic as `risk_off_session.settle` (a parity test pins it).
  Wording helpers, `hold_items` / `done_tickers`, `keep_riders`: see each docstring.

C2 (row FixedPctTrimRepeatsAfterLog; owner 2026-12-22): `fixed_trim_pace.net` widens the window
from today to every net sale of the name since its last high (the deterioration peak session or the
profit-lock high close). This module supplies the pieces it shares:
  Ctx.pace          the journal's per-session flows (`fixed_trim_pace.read`), None = C1 only
  Ctx.win_first     the first session of today's sale window (set by `read`; the unread rider
                    needs it when the journal gave no `pace`)
  settle_count(held, sold, pct) -> (state, k, target)
                    the REST / DONE arithmetic, shared by `net` and `fixed_trim_pace.net`
  Ctx.record(..., when=, payload=)   a done entry may carry its own window phrase ("since its
                    Mon Dec 14 peak") and the deterioration payload; the wording helpers read the
                    entry's own `when`, so a held line names its window
  HELD_ACTION       the hold entry's action for a since-variant ("TRIM — rest held"); C1's stays
                    HOLD_ACTION. A since-variant sentence ends with what resets the trim (a new high
                    or a material add; the profit-lock: a new high close or a buy)
  tier_rows(done)   one row per deterioration done / held name with a payload: the tier is the
                    record (option (c)), so a covered name still gets its exit_signals row

Owner 2026-12-22 (Q1 as recommended): the risk-off same-day rules carry over. Every SELL counts
whatever its reason, in whole shares; a non-trading day counts the session before it; an unread
journal keeps the card with a rider. No journal and no unread flag = the old behaviour.

Pure: no streamlit, no I/O; never raises (a read it can't make leaves the card as built); inputs
are never mutated. No `$` or `**` in any text (escaping happens at render).
"""
from __future__ import annotations

import math

from stock_analyzer import risk_off_session
from stock_analyzer import sold_today as _sold_today_mod
from stock_analyzer.constants import MATERIAL_ADD_RESET_THRESHOLD
from stock_analyzer.trim_sizing import fmt_shares

HOLD_KIND = risk_off_session.FIXED_TRIM_HOLD_KIND
HOLD_ACTION = "TRIM — done today"
HELD_ACTION = "TRIM — rest held"      # a C2 entry: the sale was in an earlier session
RIDER_KEY = "fixed_trim_rider"        # the UNREAD rider text, on the card, so a fold can't lose it

FRESH = "fresh"
REST = "rest"
DONE = "done"
DONE_UNKNOWN = "done_unknown"
UNREAD = "unread"

KIND_DETERIORATION = "deterioration"
KIND_PROFIT_LOCK = "profit_lock"
KIND_SELL_SIGNAL = "sell_signal"      # SellSignalEitherOr: the composite Sell-signal trim (`sell_signal_trim`)
_LABEL = {KIND_DETERIORATION: "Deterioration trim", KIND_PROFIT_LOCK: "Profit-lock trim",
          KIND_SELL_SIGNAL: "Sell-signal trim"}

_EPS = 1e-9   # float noise guard on the remaining-shares floor; not a policy value
_HOLD_TAIL = risk_off_session.HOLD_TAIL


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _plural(n, one: str, many: str) -> str:
    return one if n == 1 else many


class Ctx:
    """One build's view of today's sales. `done` collects the names the netting finished
    (`record`); `fork()` is a copy with its own empty list (the breach-alternate pass, which
    re-runs the card builders and must not record twice)."""
    __slots__ = ("sold", "unread", "when", "wired", "done", "pace", "win_first", "rest",
                 "sell_lines", "sell_outcomes")

    def __init__(self, sold=None, unread=False, when=risk_off_session.TODAY, wired=False,
                 pace=None, win_first=None):
        self.sold = sold
        self.unread = bool(unread)
        self.when = when
        self.wired = bool(wired)
        self.pace = pace          # `fixed_trim_pace.Pace` (C2), None = C1 only
        self.win_first = win_first   # first session of today's sale window (C2's unread rider)
        self.done: list = []
        self.rest: dict = {}      # {TICKER: k}: the cards sized to "k more" this build (the email box)
        # SellSignalEitherOr: the visible "no card, and why" lines of the Sell-signal trim (a sub-share
        # hold, an unreadable share count) for the Brief's `sell_signal_subshare`; a fork has its own
        self.sell_lines: list = []
        # SellSignalEitherOr fix round 1 (B1): {TICKER: outcome} for every Sell name that reached
        # `sell_signal_trim.decide` (the Brief's `sell_signal_outcomes`, the Playbook relay's source);
        # None = the recording failed (couldn't build), {} = no Sell name decided
        self.sell_outcomes: "dict | None" = {}

    def fork(self) -> "Ctx":
        return Ctx(self.sold, self.unread, self.when, self.wired, self.pace, self.win_first)

    def record(self, kind: str, ticker, sold, pct, when=None, payload=None,
               last_sold_on=None) -> None:
        """`last_sold_on`: the date of the latest counted sale; only the Sell-signal line prints it
        ("(last on Thu Dec 10)")."""
        self.done.append({"kind": kind, "ticker": _norm(ticker), "sold": sold, "pct": pct,
                          "when": when, "payload": payload, "last_sold_on": last_sold_on})

    def record_rest(self, ticker, k, kind) -> None:
        """A card sized to the REST of a trim ("k more shares"): the Brief's `fixed_trim_rest`
        carries it so the 09:45 email box can say how many are left. The box carries saved
        deterioration TRIM rows only, so a profit-lock remainder is ignored here (it would print
        the profit-lock's count on the deterioration row). A fork's rest stays on the fork (the
        breach-alternate pass), like its `done`."""
        if kind == KIND_DETERIORATION:
            self.rest[_norm(ticker)] = k


def read(trades_df, trades_unread, today) -> Ctx:
    """The build's Ctx. Any exception gives an unwired Ctx (the old behaviour)."""
    try:
        sold = None
        if trades_df is not None:
            sold = _sold_today_mod.net_shares_sold_between(
                trades_df, *risk_off_session.sale_window(today))
        unread = bool(trades_unread) or (trades_df is not None and sold is None)
        return Ctx(sold=sold, unread=unread, when=risk_off_session.when_word(today),
                   wired=(trades_df is not None or bool(trades_unread)),
                   win_first=risk_off_session.sale_window(today)[0])
    except Exception:  # noqa: BLE001 - fail toward the old behaviour
        return Ctx()


def _state(state, trim_shares=None, target=None, sold=None) -> dict:
    return {"state": state, "trim_shares": trim_shares, "target": target, "sold": sold}


def settle_count(held, sold, pct) -> tuple:
    """`(state, k, target)` for a fixed-percent trim of `held` shares after `sold` shares went:
    base = held + sold, target = floor(base x pct / 100), k = floor(target - sold). k >= 1 is
    REST (k whole shares left), else DONE (k 0). Callers guarantee sold >= 1, held > 0, pct > 0."""
    target = math.floor((held + sold) * pct / 100.0)
    k = int(math.floor(target - sold + _EPS))
    if k >= 1:
        return REST, k, target
    return DONE, 0, target


def net(ctx, ticker, held, pct) -> dict:
    """Net a fixed-percent trim of `held` shares of `ticker` against today's sales. See the
    module doc. Never raises; anything unreadable is FRESH (size as built)."""
    try:
        if not isinstance(ctx, Ctx) or not ctx.wired:
            return _state(FRESH)
        if ctx.unread:
            return _state(UNREAD)
        t = _norm(ticker)
        sold = ctx.sold
        if not t or not isinstance(sold, dict) or t not in sold:
            return _state(FRESH)
        s = sold[t]
        if s is None:
            return _state(DONE_UNKNOWN)
        s = _num(s)
        h, p = _num(held), _num(pct)
        if s is None or s < 1 or h is None or h <= 0 or p is None or p <= 0:
            return _state(FRESH)      # nothing readable to net against / a sub-share sale
        state, k, target = settle_count(h, s, p)
        return _state(state, k, target, s)
    except Exception:  # noqa: BLE001
        return _state(FRESH)


# ── wording ─────────────────────────────────────────────────────────────────────────────

def _own(when) -> str:
    """"today's" on a trading day, "the" on a non-trading day ("since the last session"). A
    missing `when` reads as today (a carrier written without one)."""
    return "the" if (isinstance(when, str) and when != risk_off_session.TODAY) else "today's"


own_word = _own


def _sh(n) -> str:
    return f"{fmt_shares(n)} {_plural(n, 'share', 'shares')}"


def unread_rider(ticker: str, when: str = risk_off_session.TODAY) -> str:
    return risk_off_session.unread_rider(ticker, when)


def det_rest_directive(t: str, k: int, s, pct: float, when: str, tail: str) -> str:
    """The deterioration TRIM card's directive for the rest of the trim; `tail` is the existing
    "Down X% from its $P peak, below the N-day trend, and lagging the market." text."""
    head = (f"Trim {k} more {_plural(k, 'share', 'shares')} of {t} into the weakness: the rest "
            f"of {_own(when)} {pct:.0f}% deterioration trim (you already sold {_sh(s)} of {t} "
            f"{when}).")
    return f"{head} {tail}".strip()


def lock_rest_text(t: str, k: int, s, pct: float, when: str) -> str:
    """The sentence appended to the profit-lock card's why for the rest of the trim."""
    return (f"Sell {k} more {_plural(k, 'share', 'shares')}: the rest of {_own(when)} "
            f"{pct:.0f}% profit-lock trim (you already sold {_sh(s)} of {t} {when}).")


def lock_done_text(t: str, s, pct: float, when: str) -> str:
    """The sentence ending the profit-lock card's why when the sale covers the trim."""
    since = _since(when)   # a C2 window phrase ends with what resets the trim
    if s is None:
        # the count is unread: the decision stands (the stop leg only), and the card says why
        # instead of claiming a confirmed cover
        now = " today" if when == risk_off_session.TODAY else ""
        text = (f"You sold {t} {when} (the share count couldn't be read): no further "
                f"profit-lock trim{now}; raise the stop on the rest.")
        return f"{text} {_COUNT_ASK} {_reset(t, KIND_PROFIT_LOCK)}" if since else text
    text = (f"The {_sh(s)} of {t} you sold {when} {_plural(s, 'covers', 'cover')} "
            f"{_own(when)} {pct:.0f}% profit-lock trim: raise the stop on the rest.")
    return f"{text} {_reset(t, KIND_PROFIT_LOCK)}" if since else text


# what ends a since-variant hold: a deterioration trim re-arms on a new high or a material add
# (`exit_advisor` moves the peak anchor on the add); the profit-lock high-water restarts at any buy
_RESET_DET = (f"A new high, or an add of {MATERIAL_ADD_RESET_THRESHOLD:.0f}% or more of the "
              "position, resets this trim.")
_RESET_LOCK = "A new high close or a buy of {t} resets this trim."
# the Sell-signal trim re-arms only on a material add (`exit_advisor.peak_since_date` moves the anchor)
_RESET_SELL = (f"A buy of {MATERIAL_ADD_RESET_THRESHOLD:.0f}% or more of the position resets "
               "this trim.")
# a logged trade's share count can't be edited in place, only deleted (📒 Trade Journal → 📋 Trade
# History, app.py "🗑️ Delete selected trade(s)") and logged again
_COUNT_ASK = ("Delete that sale under 📒 Trade Journal → 📋 Trade History and log it again with its "
              "share count, and the app sizes the rest.")


def _reset(t: str, kind) -> str:
    if kind == KIND_SELL_SIGNAL:
        return _RESET_SELL
    return _RESET_LOCK.format(t=t) if kind == KIND_PROFIT_LOCK else _RESET_DET


def _since(when) -> bool:
    """A C2 window phrase ("since its Mon Dec 14 peak", "on Wed Dec 16"), not C1's today wording."""
    return (isinstance(when, str)
            and when not in (risk_off_session.TODAY, risk_off_session.SINCE_LAST_SESSION))


def _last_on(kind, last_on) -> str:
    """" (last on Thu Dec 10)" for the Sell-signal kind when the latest counted sale's date is
    known, else "" (the deterioration and profit-lock lines never print it)."""
    if kind != KIND_SELL_SIGNAL or last_on is None:
        return ""
    try:
        return f" (last on {risk_off_session._fmt_date(last_on)})"
    except Exception:  # noqa: BLE001
        return ""


def _sentence(t: str, s, pct: float, when: str, own=None, kind=None, last_on=None) -> str:
    """One name's "no further trim" sentence, without the kind label. `own` is the entry's own
    window phrase (C2); it wins over `when` (C1's per-build word) when set. `kind` picks the
    since-variant's reset sentence."""
    if own is not None:
        when = own
    if _since(when):
        if s is None:
            return (f"no further trim on {t}: you sold {t} {when} "
                    f"(the share count couldn't be read). {_HOLD_TAIL} {_COUNT_ASK} "
                    f"{_reset(t, kind)}")
        return (f"no further trim on {t}: the {fmt_shares(s)} "
                f"{_plural(s, 'share you sold', 'shares you sold')} {when}{_last_on(kind, last_on)} "
                f"{_plural(s, 'covers', 'cover')} the {pct:.0f}% trim. {_HOLD_TAIL} "
                f"{_reset(t, kind)}")
    if when != risk_off_session.TODAY:
        if s is None:
            return (f"no further trim on {t}: you sold {t} {when} "
                    f"(the share count couldn't be read). {_HOLD_TAIL}")
        return (f"no further trim on {t}: the {fmt_shares(s)} "
                f"{_plural(s, 'share you sold', 'shares you sold')} {when} "
                f"{_plural(s, 'covers', 'cover')} the {pct:.0f}% trim. {_HOLD_TAIL}")
    if s is None:
        return (f"no further trim on {t} today: you sold {t} today "
                f"(the share count couldn't be read). {_HOLD_TAIL}")
    return (f"no further trim on {t} today: the {fmt_shares(s)} "
            f"{_plural(s, 'share you sold today covers', 'shares you sold today cover')} "
            f"today's {pct:.0f}% trim. {_HOLD_TAIL}")


def _stands(sentence: str, t: str) -> str:
    return sentence.replace(_HOLD_TAIL, f"The other sale of {t} on today's Brief stands.", 1)


def _valid(done, kind=None) -> list:
    return [d for d in (done or []) if isinstance(d, dict) and d.get("ticker")
            and (kind is None or d.get("kind") == kind)]


def done_text(done, when: str = risk_off_session.TODAY, other_sale=(),
              kind=KIND_DETERIORATION, *, conditional=()) -> "str | None":
    """The visible "no further trim" line of one kind (default deterioration; the profit-lock card
    explains itself), or None. One "Deterioration trim:" prefix, the one-name sentences joined
    after it. A name in `other_sale` (another Act sell card on it) says that sale stands instead
    of "Hold the rest.". `kind=KIND_SELL_SIGNAL` builds the Sell-signal line (the Brief's
    `sell_signal_done`). A name in `conditional` (its final Act Today card carries an "if it hasn't
    reported yet, sell ..." leg) points at that card instead of "Hold the rest." (after the
    stands variant, appended). Never raises."""
    try:
        items = _valid(done, kind)
        if not items:
            return None
        other = frozenset(_norm(t) for t in (other_sale or ()))
        cond = frozenset(_norm(t) for t in (conditional or ()))
        parts = []
        seen = set()
        for d in items:
            t = d["ticker"]
            if t in seen:
                continue
            seen.add(t)
            sen = _sentence(t, _num(d.get("sold")), float(d.get("pct")), when, d.get("when"),
                            d.get("kind"), d.get("last_sold_on"))
            sen = _stands(sen, t) if t in other else sen
            sen = risk_off_session.point_at_card(sen, t) if t in cond else sen
            # each sentence after the first starts a new sentence, so it is capitalised
            parts.append(sen if not parts else sen[:1].upper() + sen[1:])
        return f"{_LABEL[kind]}: " + " ".join(parts)
    except Exception:  # noqa: BLE001
        return None


def hold_items(done, when: str = risk_off_session.TODAY, other_sale=(), *, conditional=()) -> list:
    """One hold entry per done name (both kinds), shaped like a `decision_bucket.
    reduce_call_items` value. A name done under both kinds gets one entry. A name in
    `conditional` points at its Act Today card instead of "Hold the rest."."""
    out: list = []
    try:
        other = frozenset(_norm(t) for t in (other_sale or ()))
        cond = frozenset(_norm(t) for t in (conditional or ()))
        seen = set()
        for d in _valid(done):
            t = d["ticker"]
            if t in seen:
                continue
            seen.add(t)
            sen = _sentence(t, _num(d.get("sold")), float(d.get("pct")), when, d.get("when"),
                            d.get("kind"), d.get("last_sold_on"))
            if t in other:
                sen = _stands(sen, t)
            if t in cond:
                sen = risk_off_session.point_at_card(sen, t)
            held = _since(d.get("when"))
            out.append({"ticker": t, "kind": HOLD_KIND,
                        "action": HELD_ACTION if held else HOLD_ACTION,
                        "directive": f"{_LABEL.get(d.get('kind'), 'Trim')}: {sen}"})
    except Exception:  # noqa: BLE001
        return []
    return out


_TIER_KEYS = ("price", "dd_from_peak_pct", "pnl_pct", "below_ma_count", "rel_strength")


def tier_rows(done) -> list:
    """One row per DETERIORATION done / held name that carries a dict payload (`record(...,
    payload=)`), first entry wins per ticker: {ticker, price, dd_from_peak_pct, pnl_pct,
    below_ma_count, rel_strength}. The tier is the record (option (c)): a name whose trim is
    covered or held still gets its exit_signals row. Profit-lock entries and entries without a
    payload are skipped. Never raises ([] on error)."""
    out: list = []
    try:
        seen = set()
        for d in _valid(done, KIND_DETERIORATION):
            p = d.get("payload")
            t = d["ticker"]
            if not isinstance(p, dict) or t in seen:
                continue
            seen.add(t)
            out.append({"ticker": t, **{k: p.get(k) for k in _TIER_KEYS}})
    except Exception:  # noqa: BLE001
        return []
    return out


def done_tickers(ctx, done):
    """Sorted done tickers; [] when the journal was readable and nothing is covered; None when
    the sold count couldn't be read (unread journal) or the netting was not wired."""
    if not isinstance(ctx, Ctx) or not ctx.wired or ctx.unread:
        return None
    return sorted({d["ticker"] for d in _valid(done)})


def keep_riders(cards) -> list:
    """Copies of the cards that lost their UNREAD rider (`RIDER_KEY`) with it re-appended to the
    `directive` (an Act card) or the `why` (a Review profit-lock card still sizing a trim). A fold
    rewrites a deterioration directive from its size-free text, which would drop the rider and let
    "couldn't check" read as clean. Cards that kept it, or never had one, are returned as the
    same objects. Never raises."""
    out: list = []
    for c in (cards if isinstance(cards, (list, tuple)) else []):
        try:
            rider = c.get(RIDER_KEY) if isinstance(c, dict) else None
            if isinstance(rider, str) and rider:
                a = c.get("action")
                if isinstance(a, dict):                       # a Review card: only a live trim
                    field, live = "why", a.get("type") == "TRIM_AND_TIGHTEN"
                else:
                    field, live = "directive", True
                if live and rider not in str(c.get(field) or ""):
                    new = dict(c)
                    base = str(new.get(field) or "").strip()
                    new[field] = f"{base} {rider}".strip()
                    if field == "directive" and isinstance(new.get("reason"), str):
                        new["reason"] = f"{new['reason']} {rider}".strip()
                    out.append(new)
                    continue
        except Exception:  # noqa: BLE001
            pass
        out.append(c)
    return out

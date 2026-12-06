"""Gate module: a covered risk-off trim folds into the same-name sale on 🏠 Act Today
(R4 C3, docs/plans/r4-sell-cards.md row #7 ActCountTwoCardsOneSale; owner Q3 2026-12-06).

`risk_off_pool.settle_brief` only adds a "don't add this on top" sentence to a risk-off
card whose name another Act / Review item already sells at least as much of, so that name
showed two Act Today cards for one sale and every count (dock, sidebar, Summary) was one
too high. This collapses such a card into its same-name sale as a rider, at the VIEW level
only: `act_today_view` applies it to its own copy of `active`. The Brief
(`daily_brief["act_today"]`), the RISK_OFF `exit_signals` capture, the email and the history
all keep the risk-off item.

  collapse(active) -> {"active": [...], "collapsed": [...]}

THE RULE: `cover` = `act_sell_cover.sell_cover_summary` of `active` minus its risk-off cards
(a risk-off card is never a cover, owner Q2 2026-11-27). A risk-off card on T whose
`cover_state(cover_for(cover, T), its trim_shares)` is `covered` (an exit, a same-name sale
of at least its shares, or a card that sizes no trade beside a same-name sale) is removed and
the same-name item with the LARGEST own cover for T carries a `RIDER_KEY` line (an exit
counts as largest, then the largest known share count, the first on a tie). `partial`,
`unknown` and `show` keep both cards unchanged (the card is never hidden on a guess).

A news fold (`decision_bucket._reconcile_act`, `daily_briefing`'s `_fold_news`) can have put its
"also flagged on recent negative headlines" note on the card this removes; that note is carried
onto the host as `RISK_OFF_NEWS_KEY`, unless the host already shows it (its own
`NEWS_FOLD_NOTE_KEY`, or the text already in its `why`).

Pure (no streamlit, no I/O); inputs are never mutated (the host is a copy); a non-list input
is returned as is and a non-dict item passes through in place. The rider is plain text with
no `$`, `**` or share count (🙈 Hide values masks shares); the renderer escapes it.
"""
from __future__ import annotations

from stock_analyzer import act_sell_cover
from stock_analyzer.decision_bucket import NEWS_FOLD_NOTE_KEY

RISK_OFF_KIND = "risk_off_derisk"
RIDER_KEY = "risk_off_rider"
# The news note a dropped risk-off card carried (`decision_bucket.NEWS_FOLD_NOTE_KEY`),
# moved onto the host so the "also flagged on negative headlines" disclosure is not lost.
# Raw text (a headline is feed text): each renderer escapes it at its own sink.
RISK_OFF_NEWS_KEY = "risk_off_news_note"

_RIDER_SALE = ("🛡️ Today's risk-off de-risk also names {t}; this sale sells at least as "
               "much, so it is one sale, not two.")
_RIDER_ZERO = ("🛡️ Today's risk-off de-risk also names {t}; it sizes less than one share, so "
               "this sale covers it: one sale, not two.")
_RIDER_EXIT = ("🛡️ Today's risk-off de-risk also names {t}; this exit sells the whole "
               "position, so it is one sale, not two.")


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def _is_risk_off(item) -> bool:
    return isinstance(item, dict) and item.get("kind") == RISK_OFF_KIND


def _rank(cov: dict):
    """Sort key for a host candidate's own cover: exit > largest known shares > unknown."""
    if cov.get("exit") is True:
        return (2, 0)
    n = act_sell_cover.valid_shares(cov.get("shares"))
    return (1, n) if n is not None else (0, 0)


def _host_index(items: list, ticker: str):
    """(index, cover) of the same-name item with the largest own cover, or None."""
    best = None
    best_key = None
    for idx, it in enumerate(items):
        if _is_risk_off(it):
            continue
        cov = act_sell_cover.item_covers(it).get(ticker)
        if cov is None:
            continue
        key = _rank(cov)
        if best is None or key > best_key:        # strict: the first wins a tie
            best, best_key = (idx, cov), key
    return best


def _rider(t: str, host_cov: dict, need) -> str:
    if host_cov.get("exit") is True:
        return _RIDER_EXIT.format(t=t)
    if act_sell_cover.valid_need(need) == 0:
        # trim_shares 0 means 25% of the held shares is under one share
        # (exit_advisor.assess_risk_off_derisk floors it); a row whose share count can't be
        # read has weight 0 and gets no risk-off card, so 0 is never "size unknown".
        return _RIDER_ZERO.format(t=t)
    return _RIDER_SALE.format(t=t)


def _news_note(card: dict) -> str:
    n = card.get(NEWS_FOLD_NOTE_KEY)
    return n.strip() if isinstance(n, str) else ""


def collapse(active) -> dict:
    """See the module doc. Returns {"active": [...], "collapsed": [...]}."""
    if not isinstance(active, list):
        return {"active": active, "collapsed": []}
    if not any(_is_risk_off(i) for i in active):
        return {"active": list(active), "collapsed": []}

    others = [i for i in active if not _is_risk_off(i)]
    cover = act_sell_cover.sell_cover_summary(others, [])

    drop: set = set()
    hosts: dict = {}                               # index in `active` -> {"rider", "news"}
    for idx, it in enumerate(active):
        if not _is_risk_off(it):
            continue
        t = _norm(it.get("ticker"))
        if not t:
            continue
        state = act_sell_cover.cover_state(
            act_sell_cover.cover_for(cover, t), it.get("trim_shares"))
        if state != act_sell_cover.STATE_COVERED:
            continue
        host = _host_index(active, t)
        if host is None:
            continue                               # no same-name sale to carry it: keep
        h_idx, h_cov = host
        drop.add(idx)
        slot = hosts.setdefault(h_idx, {"rider": _rider(t, h_cov, it.get("trim_shares")),
                                        "news": ""})
        note = _news_note(it)
        h_item = active[h_idx]
        h_why = h_item.get("why")
        if (note and note not in slot["news"]
                and not _news_note(h_item)
                and not (isinstance(h_why, str) and note in h_why)):
            slot["news"] = f"{slot['news']}  {note}".strip()

    out: list = []
    collapsed: list = []
    for idx, it in enumerate(active):
        if idx in drop:
            collapsed.append(dict(it))
        elif idx in hosts:
            new = dict(it)
            new[RIDER_KEY] = hosts[idx]["rider"]
            if hosts[idx]["news"]:
                new[RISK_OFF_NEWS_KEY] = hosts[idx]["news"]
            out.append(new)
        else:
            out.append(it)
    return {"active": out, "collapsed": collapsed}

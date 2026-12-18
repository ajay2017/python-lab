"""Gate module: one sell ask per name on the standing surfaces (R4 C2,
docs/plans/r4-sell-cards.md §3 "C2"; owner decision Q2, 2026-12-06).

🔧 Tune-up can carry two sell asks on the SAME holding: the beta card ("Sell ≈N% of X",
the trim that reaches the beta target) and the single-name ceiling card (X is over the
single-name ceiling). Each is settled against Act Today on its own
(`tuneup_cover.reconcile_trim_drivers`, `held_trim_owner.reconcile_tuneup`), but nothing
compared them with each other, so one name could show two sizes with a "do that sale
first" line that never mentioned the other. Pure (no streamlit, no I/O; inputs are never
mutated):

  rec_subject_need(rec) -> (subject | None, need | None)
  settle_same_name(cards) -> {"cards": [...], "notes": [str, ...]}      (Home: drops)
  same_name_annotations(recs) -> {index: caption}        (Risk Analysis: annotates only)
  risk_analysis_beta_line(subject, sell_cover, need) -> {"state", "tier", "text"}

THE RULE (`settle_same_name`, run on the Tune-up cards left after the two Act settles):
for a beta card and a single-name card on one subject, the LARGER valid size keeps its
card and the other is dropped with a visible note; on a tie the ceiling card stays. A need
of 0 (the card sizes no trade) counts as covered. A size that is unknown (None or invalid)
never decides: with both cards sized-or-not that can't be compared, BOTH stay and each
carries `same_name_note` ("not a second sale on top of the other"). Cards on other
subjects, and the Sharpe / volatility / drawdown / tail cards, pass through in place.

`risk_analysis_beta_line` is the 🔗 Risk Analysis twin of
`held_trim_owner.risk_analysis_single_name_line` for the beta card: it only annotates
(never drops) and uses the same cover states (`act_sell_cover.cover_state`).

No `$`, `**` or share count in any produced text (🙈 Hide values masks shares).
"""
from __future__ import annotations

from stock_analyzer import act_sell_cover, act_sell_mention, tuneup_cover

_BETA = "beta"
_SINGLE = "single_name_concentration"


def _norm(t) -> str:
    return str(t).strip().upper() if t is not None else ""


def rec_subject_need(rec) -> tuple:
    """(subject, need) of a beta or single-name rec / Tune-up card, else (None, None).

    beta        -> subject = `beta_levers["trim"]["ticker"]` (the name the text sells, not
                   `root_tickers[0]`); a card built by `daily_briefing._portfolio_tuneup`
                   has no `beta_levers`, so its `subject` is read instead.
    single-name -> subject = `root_tickers[0]["ticker"]`, else the card's `subject`.
    need        -> `trim_shares` read through `act_sell_cover.valid_need` (a whole number
                   >= 0; 0 = sizes no trade); None when absent or invalid (unknown).
    The subject is upper-cased. Any other type, or an unreadable subject, is (None, None)."""
    if not isinstance(rec, dict):
        return (None, None)
    rtype = rec.get("type")
    subject = None
    if rtype == _BETA:
        if "beta_levers" in rec:
            levers = rec.get("beta_levers")
            trim = levers.get("trim") if isinstance(levers, dict) else None
            subject = trim.get("ticker") if isinstance(trim, dict) else None
        else:
            subject = rec.get("subject")
    elif rtype == _SINGLE:
        roots = rec.get("root_tickers")
        first = roots[0] if isinstance(roots, (list, tuple)) and roots else None
        subject = first.get("ticker") if isinstance(first, dict) else None
        if subject is None and "root_tickers" not in rec:
            subject = rec.get("subject")
    else:
        return (None, None)
    if not isinstance(subject, str) or not _norm(subject):
        return (None, None)
    return (_norm(subject), act_sell_cover.valid_need(rec.get("trim_shares")))


def _dropped_beta_note(s: str, need=None, other_need=None) -> str:
    """Home's note for a dropped beta card. W1 C2: a dropped card that sizes 0 shares is not
    "covered ... one sale, not two"; it says it sizes no trim (see `_annotate_beta`)."""
    if need == 0 and other_need == 0:
        return (f"🔧 Neither the beta card nor the single-name size-limit card sizes a trade "
                f"on {s} today.")
    if need == 0:
        return (f"🔧 The beta card sizes no trim on {s} today; the single-name size-limit "
                f"trim is the one to follow. The beta card returns if beta is still high "
                f"after that sale.")
    return (f"🔧 The beta card's trim on {s} is covered by the single-name size-limit "
            f"card: one sale, not two. The beta card returns if beta is still high "
            f"after that sale.")


def _dropped_ceiling_note(s: str, need=None, other_need=None) -> str:
    """Home's note for a dropped single-name card; see `_dropped_beta_note`."""
    if need == 0 and other_need == 0:
        return (f"🔧 Neither the beta card nor the single-name size-limit card sizes a trade "
                f"on {s} today.")
    if need == 0:
        return (f"🔧 The single-name size-limit card sizes no trim on {s} today; the beta "
                f"card's trim is the one to follow. The size-limit card returns if {s} is "
                f"still over the limit after that sale.")
    return (f"🔧 The single-name size-limit trim on {s} is covered by the beta card's "
            f"larger trim: one sale, not two. The size-limit card returns if {s} is "
            f"still over the limit after that sale.")


def _unknown_line(s: str, other: str) -> str:
    return (f"🔧 {s} also has a {other} card, and the two sizes couldn't be compared: "
            f"this is not a second sale on top of the other.")


def _same_name_pairs(card_list) -> list:
    """[(subject, beta_index, single_name_index, drop_beta)] for each subject that has
    both a beta card and a single-name card in `card_list` (first of each kind, subjects
    in sorted order). drop_beta True = the beta card is the smaller (or 0-share) one, False
    = the ceiling card is, None = the two sizes can't be compared. The ONE decision shared
    by Home's `settle_same_name` and Risk Analysis's `same_name_annotations`."""
    first_beta: dict[str, int] = {}
    first_sn: dict[str, int] = {}
    for i, card in enumerate(card_list):
        subject, _ = rec_subject_need(card)
        if subject is None:
            continue
        if card.get("type") == _BETA:
            first_beta.setdefault(subject, i)
        else:
            first_sn.setdefault(subject, i)
    pairs = []
    for subject in sorted(set(first_beta) & set(first_sn)):
        bi, ci = first_beta[subject], first_sn[subject]
        _, b = rec_subject_need(card_list[bi])
        _, c = rec_subject_need(card_list[ci])
        if b == 0:
            drop_beta = True                       # sizes no trade = covered (both 0: the ceiling stays)
        elif c == 0:
            drop_beta = False
        elif b is None or c is None:
            drop_beta = None                       # can't compare: keep both, each with the line
        else:
            drop_beta = b <= c                     # the larger keeps its card; a tie keeps the ceiling
        pairs.append((subject, bi, ci, drop_beta))
    return pairs


def settle_same_name(cards) -> dict:
    """Settle a beta card and a single-name card on the same subject; see the module doc.

    Returns {"cards": [...], "notes": [str, ...]}. `notes` are the visible reasons for a
    dropped card (Home renders each, never a silent drop). A malformed card, a card with
    no readable subject, and every other card type pass through in place."""
    card_list = list(cards) if isinstance(cards, (list, tuple)) else []
    drop: set[int] = set()
    mark: dict[int, str] = {}                      # index -> same_name_note
    carry: dict[int, str] = {}                     # index -> earnings_note of a dropped card
    notes: list[str] = []
    for subject, bi, ci, drop_beta in _same_name_pairs(card_list):
        if drop_beta is None:
            mark[bi] = _unknown_line(subject, "single-name size-limit")
            mark[ci] = _unknown_line(subject, "beta")
        elif drop_beta:
            drop.add(bi)
            notes.append(_dropped_beta_note(subject, rec_subject_need(card_list[bi])[1],
                                            rec_subject_need(card_list[ci])[1]))
        else:
            drop.add(ci)
            notes.append(_dropped_ceiling_note(subject, rec_subject_need(card_list[ci])[1],
                                               rec_subject_need(card_list[bi])[1]))
            # R4 C7 (EarnCardDroppedUnderCover sibling): the dropped ceiling card's earnings
            # note rides on the kept beta card (it renders there already), prefixed with its
            # subject because the beta card lists several names, once: never over a note the
            # kept card has of its own.
            _en = card_list[ci].get("earnings_note")
            if (isinstance(_en, str) and _en.strip()
                    and not (isinstance(card_list[bi].get("earnings_note"), str)
                             and card_list[bi]["earnings_note"].strip())):
                carry[bi] = f"{subject}: {_en.strip()}"       # the beta card lists several names
    out: list = []
    for i, card in enumerate(card_list):
        if i in drop:
            continue
        if i in mark or i in carry:
            card = {**card,
                    **({"same_name_note": mark[i]} if i in mark else {}),
                    **({"earnings_note": carry[i]} if i in carry else {})}
        out.append(card)
    return {"cards": out, "notes": notes}


def _annotate_beta(s: str, need=None, other_need=None) -> str:
    """The note on the beta card that Home's settle would drop. W1 C2 (SameNameNoteWording
    leg b): `need` 0 = this card sizes no trade, so "one sale, not two: follow the larger one"
    would be false; it says so and points at the other trim (or, when that sizes no trade
    either, says neither does)."""
    if need == 0 and other_need == 0:
        return (f"🔧 Neither the beta card nor the single-name size-limit card sizes a trade "
                f"on {s} today.")
    if need == 0:
        return (f"🔧 The beta card sizes no trim on {s} today; the single-name size-limit "
                f"trim is the one to follow. This beta card applies afterwards only if beta "
                f"is still high.")
    return (f"🔧 The beta card's trim on {s} and the single-name size-limit trim are one "
            f"sale, not two: follow the larger one (the size-limit trim). This beta card "
            f"applies afterwards only if beta is still high.")


def _annotate_ceiling(s: str, need=None, other_need=None) -> str:
    """The note on the single-name card that Home's settle would drop; see `_annotate_beta`."""
    if need == 0 and other_need == 0:
        return (f"🔧 Neither the beta card nor the single-name size-limit card sizes a trade "
                f"on {s} today.")
    if need == 0:
        return (f"🔧 The single-name size-limit card sizes no trim on {s} today; the beta "
                f"card's trim is the one to follow. This size-limit card applies afterwards "
                f"only if {s} is still over the limit.")
    return (f"🔧 The single-name size-limit trim on {s} and the beta card's trim are one "
            f"sale, not two: follow the larger one (the beta trim). This size-limit card "
            f"applies afterwards only if {s} is still over the limit.")


def same_name_annotations(recs) -> dict:
    """{index in `recs`: caption} for 🔗 Risk Analysis: the annotate-only twin of
    `settle_same_name`. It never drops a card; each note goes on the card that Home's
    settle WOULD drop (the smaller, or 0-share, one; a tie annotates the beta card), or on
    BOTH cards when their sizes can't be compared (the "not a second sale on top of the
    other" line). Same decision (`_same_name_pairs`); no digit, `$` or `**` in any text.
    Malformed input -> {}. Inputs are never mutated."""
    rec_list = list(recs) if isinstance(recs, (list, tuple)) else []
    out: dict[int, str] = {}
    for subject, bi, ci, drop_beta in _same_name_pairs(rec_list):
        if drop_beta is None:
            out[bi] = _unknown_line(subject, "single-name size-limit")
            out[ci] = _unknown_line(subject, "beta")
        else:
            b, c = rec_subject_need(rec_list[bi])[1], rec_subject_need(rec_list[ci])[1]
            if drop_beta:
                out[bi] = _annotate_beta(subject, b, c)
            else:
                out[ci] = _annotate_ceiling(subject, c, b)
    return out


def risk_analysis_beta_line(subject, sell_cover, need) -> dict:
    """The line 🔗 Risk Analysis -> 📋 Action Plan shows on the beta card.

    -> {"state", "tier", "text"}; tier "info" / "caption" / None (nothing). Same contract
    as `held_trim_owner.risk_analysis_single_name_line`:
    sell_cover None    -> "unverified" (the Act Today cross-check couldn't run), caption.
    covered            -> "brief_owns": follow the Act Today call; this beta trim is not an
                          extra sell on top of it.
    partial / unknown  -> that state, tier "info" (`act_sell_cover.cover_note` with the
                          beta tail): the Act sell is smaller than (or of a size we can't
                          compare with) this card; the card stays.
    else "show" (the name has no Act Today sell): tier None, nothing to say.
    `need` = the card's own trim in whole shares (`rec["trim_shares"]`).
    No `$` or `**` in any text (st.info / st.caption render markdown)."""
    t = _norm(subject)
    if sell_cover is None:
        return {"state": "unverified", "tier": "caption",
                "text": act_sell_mention.unverified_caption("risk", t)}
    entry = act_sell_cover.cover_for(sell_cover, t)
    state = act_sell_cover.cover_state(entry, need)
    if state == act_sell_cover.STATE_COVERED:
        return {"state": "brief_owns", "tier": "info",
                "text": (f"{t} already has a sell in today's Act Today call (🏠 Home). "
                         f"Follow that call first; this beta trim is not an extra sell on "
                         f"top of it today, and the beta card shows again only if beta is "
                         f"still high afterwards.")}
    if state in (act_sell_cover.STATE_PARTIAL, act_sell_cover.STATE_UNKNOWN):
        return {"state": state, "tier": "info",
                "text": act_sell_cover.cover_note(
                    state, t, "beta trim", tail=tuneup_cover._BETA_AFTER, entry=entry)}
    return {"state": "show", "tier": None, "text": None}

"""The correlated-group cap on its surfaces: adapters between `group_cap` (the decision) and
Grow Today, Home and the pages that read Home's published read.

ClusterWeightUncapped C2a (docs/plans/cluster-weight-b-c.md). `group_cap` decides; this module
only adapts shapes: strict weights from the holdings frame, candidate bundles from Grow Today's
inputs, the cache entry Home publishes (`_group_cap_cache`) and how a consumer reads it, the
coarse memo signature, the Grow Today final pass with a never-unfiltered fallback, the overflow
hold, and the plain lines of the held block. Every text here states the call (held / no
decision) and what clears it; nothing informs.

Never raises to a caller. A failure reads as the unread decision (every pick and add held), never
as a clear. Pure: pandas / sibling pure modules. No streamlit, no db, no clock (the caller passes
`today`).

C2b adds the read Home publishes for the pages (`read_for_publish`), the Watchlist caution label
and the Grow Today pick-hold groups the Home caption names. C3 adds the cron's side: the read from
the headless context (`read_for_ctx`), the held counts, and the log and failure lines.
"""
from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from stock_analyzer import cap_room, group_cap
from stock_analyzer.constants import GROUP_CEILING

GROUP_BUCKETS = ("group_held_picks", "group_held_adds", "group_held_other")
GROUP_CARD_BUCKETS = ("group_held_pick_cards", "group_held_add_cards")

_DIDNT_COMPLETE = "the group check didn't complete"
_UNREAD_READ = {"state": "unread", "reason": _DIDNT_COMPLETE}


def _lst(v) -> list:
    return v if isinstance(v, list) else []


def _unread_read() -> dict:
    return dict(_UNREAD_READ)


# ── weights and candidates ────────────────────────────────────────────────────
def strict_weights(port_df) -> "dict | None":
    """{TICKER: weight % or None} from the holdings frame, for `group_cap.read`: the "Gate
    Weight (%)" column when it exists, else "Weight (%)". A missing / NaN / non-numeric / bool
    cell is None (unknown, never 0). A frame that is missing or garbled (not a DataFrame, no
    Ticker or no weight column) is None; an empty frame is {}. A ticker on two rows sums, and
    is None when either row is unknown."""
    try:
        if not isinstance(port_df, pd.DataFrame):
            return None
        if port_df.empty:
            return {}
        if "Ticker" not in port_df.columns:
            return None
        col = "Gate Weight (%)" if "Gate Weight (%)" in port_df.columns else "Weight (%)"
        if col not in port_df.columns:
            return None
        out: dict = {}
        for t, w in zip(port_df["Ticker"], port_df[col]):
            n = group_cap._norm(t)
            if not n:
                continue
            wt = group_cap._wt(w)
            out[n] = group_cap._sum_strict([out[n], wt]) if n in out else wt
        return out
    except Exception:
        return None


def _bundle_ok(b) -> bool:
    return isinstance(b, dict) and (b.get("df") is not None or b.get("history") is not None)


def candidate_bundles(grow_composites, etf_candidates) -> dict:
    """{TICKER: held_data-shaped bundle} for the names Grow Today sizes picks from: the stock
    composites ({ticker: load_all() bundle}) and the ETF candidate items ({"ticker", "bundle"}).
    A name with no usable bundle is omitted (it reads "no decision" in `group_cap.decide`)."""
    out: dict = {}
    try:
        if isinstance(grow_composites, Mapping):
            for k, v in grow_composites.items():
                n = group_cap._norm(k)
                if n and _bundle_ok(v):
                    out[n] = v
        if isinstance(etf_candidates, (list, tuple)):
            for ec in etf_candidates:
                if not isinstance(ec, dict):
                    continue
                n = group_cap._norm(ec.get("ticker"))
                if n and _bundle_ok(ec.get("bundle")):
                    out[n] = ec["bundle"]
    except Exception:
        return out
    return out


# ── the cache Home publishes and how a consumer reads it ──────────────────────
def cache_entry(read, *, day, epoch, built_at) -> dict:
    """The `_group_cap_cache` value: the read plus the ET day, portfolio epoch and build time
    it describes."""
    try:
        d = group_cap._today_date(day).isoformat()
    except Exception:
        d = None
    return {"day": d, "epoch": epoch, "built_at": built_at, "read": read}


def read_from_cache(cache, today, epoch, *, missing_why=None) -> dict:
    """Home's read from `_group_cap_cache`, only when it describes `today` (ET) and the current
    portfolio epoch; otherwise the unread read with Home's "not loaded" reason (or `missing_why`
    when given: Home's own line can't tell the owner to open Home), so a consumer holds with the
    reason and never decides from a stale or absent read."""
    try:
        if (isinstance(cache, dict) and isinstance(cache.get("read"), dict)
                and epoch is not None
                and cache.get("day") == group_cap._today_date(today).isoformat()
                and cache.get("epoch") == epoch):
            return cache["read"]
    except Exception:
        pass
    if isinstance(missing_why, str) and missing_why:
        return {"state": "unread", "reason": missing_why}
    from stock_analyzer import budget_view            # lazy: budget_view imports a wide set
    return {"state": "unread", "reason": budget_view.HOME_NOT_LOADED_WHY}


def read_for_publish(bundle_read, fresh_read):
    """The read Home publishes in `_group_cap_cache`: the one the DISPLAYED Brief was built with
    (the memo bundle's `_group_read`) when it is a dict, else this run's fresh read (a bundle
    memoised before the key, or a fresh build), so 📋 Watchlist / 📈 Analysis / 🏠 Research never
    decide from a different read than the memoised Grow Today."""
    return bundle_read if isinstance(bundle_read, dict) else fresh_read


# ── decisions ─────────────────────────────────────────────────────────────────
def decide_for(read, ticker, candidate) -> dict:
    """`group_cap.decide` for one name: an add when the name is held in an ok read, else a new
    buy with `candidate` (its held_data-shaped bundle, or None)."""
    held = (isinstance(read, dict) and read.get("state") == "ok"
            and isinstance(read.get("held_weights"), dict)
            and group_cap._norm(ticker) in read["held_weights"])
    return group_cap.decide(read, ticker, held=bool(held), candidate=candidate)


def clause(d) -> "str | None":
    """The decision's text without its leading "Not buying today: " / "Not an add today: " /
    "No buy decision: " / "No add decision: " / "No buy decision on correlated groups today: "
    (split on the first ": "), or None for a clear / non-decision."""
    if not isinstance(d, dict) or d.get("decision") == group_cap.CLEAR:
        return None
    reason = d.get("reason")
    if not isinstance(reason, str) or not reason:
        return None
    _head, sep, tail = reason.partition(": ")
    return tail if sep else reason


def memo_signature(read) -> tuple:
    """A coarse, hashable digest of a read for the Home memo: (state, as_of, groups as (member
    tickers, at-or-above-cap flag or None), unmeasured tickers, reason). Weights are left out:
    live prices refresh every 45 seconds, so the full `group_cap.signature` would miss the memo
    on every rerun; the cap flag still changes the digest when a group crosses the cap."""
    if not isinstance(read, dict):
        return (None,) * 5
    comps = _lst(read.get("components"))
    cap = read.get("cap")
    groups = []
    for i in _lst(read.get("groups")):
        if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(comps):
            c = comps[i]
            lo = c.get("lo")
            firm = bool(lo >= cap) if (group_cap._real(lo) and group_cap._real(cap)) else None
            members = c.get("tickers")
            groups.append((tuple(members) if isinstance(members, (list, tuple)) else (), firm))
    um = tuple(sorted(str(u.get("ticker")) for u in _lst(read.get("unmeasured"))
                      if isinstance(u, dict)))
    return (read.get("state"), read.get("as_of"), tuple(groups), um, read.get("reason"))


# ── Grow Today ────────────────────────────────────────────────────────────────
def _day_held(grow: dict) -> bool:
    return isinstance(grow.get("entry_hold"), dict) or grow.get("tone") == "bear"


def _norm_map(candidates) -> dict:
    out: dict = {}
    if isinstance(candidates, Mapping):
        for k, v in candidates.items():
            n = group_cap._norm(k)
            if n:
                out[n] = v
    return out


def hold_overflow(grow, read, candidates):
    """Moves each `overflow_picks` item the group cap does not clear to `group_held_other`
    (carrying the decision's reason and clears_when; never ledgered). A new dict; `grow` is never
    mutated. The key is always present. A grow that is not a dict is returned as given; a day
    already held (entry_hold set, or a bear tone) moves nothing. A name that stays is a copy
    carrying `group_room` (`group_cap.room_stamp`, the post-trade room's input, C5b)."""
    if not isinstance(grow, dict):
        return grow
    out = dict(grow)
    out["group_held_other"] = []
    if _day_held(grow):
        return out
    cands = _norm_map(candidates)
    keep = []
    for it in _lst(grow.get("overflow_picks")):
        if not isinstance(it, dict):
            keep.append(it)
            continue
        d = decide_for(read, it.get("ticker"), cands.get(group_cap._norm(it.get("ticker"))))
        if d["decision"] == group_cap.CLEAR:
            # ClusterWeightUncapped C5b: the survivor carries its group stamp (a copy)
            keep.append({**it, "group_room": group_cap.room_stamp(
                d, read.get("as_of") if isinstance(read, dict) else None)})
            continue
        out["group_held_other"].append({
            **it, "gate_id": None, "check": d["check"],
            "reason": d["reason"], "clears_when": d["clears_when"]})
    if "overflow_picks" in grow:
        out["overflow_picks"] = keep
    return out


def attach_room_links(grow, read, candidates, today):
    """OQ3 (ClusterWeightUncapped C5b): a NEW grow carrying `room_links` = `cap_room.link_candidates`
    over the CLEAR, not-held names Grow Today sized picks from (the surviving `new_picks` and
    `overflow_picks`; a priceless pick joins too, since `allocate` can size it off its own sizing,
    C3b-8b), measured on the candidate bundles the group pass already loaded, so the
    post-trade room merges candidates that move together into one group. Added only when two or
    more names are measured; otherwise `grow` is returned as given. A name with no usable bundle
    reads as an unmeasured pair (the worst case), never as unlinked. A grow that is not a dict, or
    a day already held, is returned as given. Never mutates `grow`."""
    if not isinstance(grow, dict) or _day_held(grow):
        return grow
    held = read.get("held_weights") if isinstance(read, dict) else None
    held_names = {group_cap._norm(k) for k in held} if isinstance(held, dict) else set()
    names: list = []
    for key in ("new_picks", "overflow_picks"):
        for it in _lst(grow.get(key)):
            t = group_cap._norm(it.get("ticker")) if isinstance(it, dict) else None
            if t and t not in held_names and t not in names:
                names.append(t)
    if len(names) < 2:
        return grow
    out = dict(grow)
    out["room_links"] = cap_room.link_candidates(names, _norm_map(candidates), today)
    return out


_ALSO_HELD = "Also held when the trend lifts: "
_ALSO_HELD_UNREAD = _ALSO_HELD + _DIDNT_COMPLETE + "."


def also_held_line(d, *, lifts: str = "the trend") -> "str | None":
    """The one "Also held when {lifts} lifts: ..." sentence for a group decision `d` (A8 C1-a): 🏠 Home's
    trend-held cards. (The research report stopped calling it on 2026-12-28: owner U1 = A reversed N5,
    so the report relays the decision's own `group_decision`.) None for a CLEAR
    decision; else the decision's `clause` after the lead; a non-dict, an empty clause or any
    failure reads "the group check didn't complete" (never silent). Never raises."""
    try:
        if isinstance(d, dict) and d.get("decision") == group_cap.CLEAR:
            return None
        c = clause(d)
        if isinstance(c, str) and c:
            return f"Also held when {lifts} lifts: {c}"
    except Exception:
        pass
    return f"Also held when {lifts} lifts: {_DIDNT_COMPLETE}."


def _also_held_card(card, read, cands: dict, held: bool):
    """One greyed card: a copy, with `group_also_held` when the group cap would not clear it. A
    clear card is copied unchanged; a non-dict is kept as is; any failure reads as held."""
    if not isinstance(card, dict):
        return card
    out = dict(card)
    try:
        t = card.get("ticker")
        d = (group_cap.decide(read, t, held=True) if held
             else decide_for(read, t, cands.get(group_cap._norm(t))))
        line = also_held_line(d)
        if line is None:
            return out
        out["group_also_held"] = line
    except Exception:
        out["group_also_held"] = _ALSO_HELD_UNREAD
    return out


def annotate_trend_held(grow, read, candidates):
    """Display only: the group cap's would-be hold on each greyed trend-held card, as
    "Also held when the trend lifts: ..." in `group_also_held` (a pick card is decided as a new
    buy with its candidate bundle, an add card as an add). A NEW dict; `grow` and its cards are
    never mutated. It touches only `trend_held_pick_cards` / `trend_held_add_cards`: the
    ledgered records (`trend_held_picks` / `trend_held_adds` / `trend_held_other`), `entry_hold`,
    `new_picks`, `add_positions` and every `group_held_*` list are left alone and no gate id is
    written, so the G-37 / G-37g measurement populations stay unchanged on a trend-held day
    (plan test 12). A `read` of None (the group check not wired) returns `grow` as given; a
    grow that is not a dict is returned as given. Never raises: a failure marks the card (or,
    for the whole pass, every card) held with "the group check didn't complete", never silent."""
    if not isinstance(grow, dict) or read is None:
        return grow
    keys = (("trend_held_pick_cards", False), ("trend_held_add_cards", True))
    out = dict(grow)
    try:
        cands = _norm_map(candidates)
        for key, held in keys:
            cards = grow.get(key)
            if isinstance(cards, list):
                out[key] = [_also_held_card(c, read, cands, held) for c in cards]
    except Exception:
        for key, _held in keys:
            cards = grow.get(key)
            if isinstance(cards, list):
                out[key] = [({**c, "group_also_held": _ALSO_HELD_UNREAD} if isinstance(c, dict) else c)
                            for c in cards]
    return out


def _fallback_record(it: dict, held: bool, add_prices) -> dict:
    """A would-be-call record for a name moved because the group pass could not run."""
    tk = group_cap._norm(it.get("ticker"))
    try:
        view = group_cap._add_view(it, add_prices) if held else group_cap._pick_view(it)
        d = group_cap._unread_decision(tk, _DIDNT_COMPLETE)
        return group_cap._record(view, d, None)
    except Exception:
        return {
            "ticker": it.get("ticker"), "gate_id": None, "check": group_cap.CHECK_GROUP_UNREAD,
            "price": None, "composite_score": None, "momentum_score": None, "sector": None,
            "asset_type": None,
            "reason": ("No buy decision on correlated groups today: the group check couldn't "
                       f"run ({_DIDNT_COMPLETE})."),
            "clears_when": "the group check can run", "counterfactual": True,
            "gate_value": None, "gate_threshold": None,
        }


def _hold_everything(grow: dict, add_prices) -> dict:
    """The last-resort pass: every new pick and add moves to the group_held lists as an unread
    hold. Never returns the grow unfiltered."""
    out = dict(grow)
    out["group_cap"] = {"state": "unread", "as_of": None}
    out["group_held_picks"], out["group_held_adds"] = [], []
    out["group_held_pick_cards"], out["group_held_add_cards"] = [], []
    if _day_held(grow):
        return out

    def _move(items, held, bucket, cards):
        keep = []
        for it in _lst(items):
            if not isinstance(it, dict):
                keep.append(it)
                continue
            bucket.append(_fallback_record(it, held, add_prices))
            cards.append({k: v for k, v in it.items() if k != "sizing"})
        return keep
    if "new_picks" in grow:
        out["new_picks"] = _move(grow.get("new_picks"), False, out["group_held_picks"],
                                 out["group_held_pick_cards"])
    if "add_positions" in grow:
        out["add_positions"] = _move(grow.get("add_positions"), True, out["group_held_adds"],
                                     out["group_held_add_cards"])
    return out


def apply_grow_safely(grow, read, candidates, add_prices):
    """`group_cap.apply_to_grow`, never raising and never returning the grow unfiltered: if the
    pass raises it is retried with an unread read (every pick and add held), and if that raises
    too every pick and add is moved to the group_held lists as an unread hold."""
    if not isinstance(grow, dict):
        return grow
    try:
        return group_cap.apply_to_grow(grow, read, candidates, add_prices)
    except Exception:
        pass
    try:
        return group_cap.apply_to_grow(grow, _unread_read(), candidates, add_prices)
    except Exception:
        pass
    return _hold_everything(grow, add_prices)


# ── the held block ────────────────────────────────────────────────────────────
def pick_hold_items(grow) -> list:
    """The would-be picks the group cap held (`group_held_picks`) and the overflow names it held
    (`group_held_other`), list-safe: a missing or non-list bucket is nothing."""
    if not isinstance(grow, dict):
        return []
    return _lst(grow.get("group_held_picks")) + _lst(grow.get("group_held_other"))


_FIRM_PICKS_LABEL = "⛔ correlated-group cap"
_NODEC_PICKS_LABEL = "⏸ no group decision"


def pick_hold_groups(grow) -> list:
    """[(label, items)] for the Home caption that names the picks the group cap held: the firm
    holds (check "group") under "⛔ correlated-group cap", every no-decision item (a weight or a
    pair that can't be measured, or the check could not run) under "⏸ no group decision". Both
    labels are always present (an empty list when nothing is in it); the items are
    `pick_hold_items`, list-safe."""
    firm, nodec = [], []
    for it in pick_hold_items(grow):
        (firm if isinstance(it, dict) and it.get("check") == group_cap.CHECK_GROUP
         else nodec).append(it)
    return [(_FIRM_PICKS_LABEL, firm), (_NODEC_PICKS_LABEL, nodec)]


# ── the cron (ClusterWeightUncapped C3) ───────────────────────────────────────
def read_for_ctx(ctx, today) -> dict:
    """The cron's group read from a `headless_alert_engine._build_context` result: the SAME read
    the app builds on Home (`group_cap.read` over the raw holdings list, the held bundles and the
    holdings frame's strict weights, at ET `today`). A ctx that is not a dict is unread; a not-ok
    ctx with reason "no_holdings" (the book was read and is empty) is not_applicable, as the
    app's flat book is; any other not-ok ctx is unread. The held tickers are `ctx["held_tickers"]`
    (the raw list, built before any bundle load can drop a name), never the keys of `held_data`,
    so a holding whose bundle failed makes the read unread. Never raises."""
    try:
        if not isinstance(ctx, dict):
            return {"state": "unread", "reason": "the holdings couldn't be read"}
        if not ctx.get("ok"):
            if ctx.get("reason") == "no_holdings":
                return {"state": "not_applicable"}
            return {"state": "unread", "reason": "the holdings couldn't be loaded"}
        return group_cap.read(ctx.get("held_data"), ctx.get("held_tickers"),
                              strict_weights(ctx.get("port_df")), today)
    except Exception:
        return _unread_read()


def _bucket_counts(items) -> tuple:
    """(firm, no_decision) over a held bucket: a "group" check is a firm hold, any other item is
    a no-decision (as `held_blocks` files them)."""
    firm = nodec = 0
    for it in _lst(items):
        if not isinstance(it, dict):
            continue
        if it.get("check") == group_cap.CHECK_GROUP:
            firm += 1
        else:
            nodec += 1
    return firm, nodec


def held_counts(grow) -> dict:
    """{"held": n, "nodecision": m} over the three group buckets (`GROUP_BUCKETS`; the card
    buckets are copies of the pick / add records and are not counted twice). Never raises."""
    firm = nodec = 0
    try:
        if isinstance(grow, dict):
            for key in GROUP_BUCKETS:
                f, n = _bucket_counts(grow.get(key))
                firm, nodec = firm + f, nodec + n
    except Exception:
        return {"held": 0, "nodecision": 0}
    return {"held": firm, "nodecision": nodec}


def _ph(n: int) -> str:
    return f"{n} return" + ("" if n == 1 else "s")


def log_line(read) -> str:
    """The cron's one log line for a run's group read. ok: "entry group cap: state=ok
    as_of=2026-12-18 cap=35% groups=A+B+C 37.0% at_cap; E+F 12.5% under_cap; G+H weight_unknown
    unmeasured=N (short_history, 12 returns)" (a group is at_cap when its firm weight is at or
    above the read's cap; "weight_unknown" when a member's weight is unknown; "groups=none" and
    "unmeasured=none" when empty); unread: "entry group cap: state=unread reason=..."; not
    applicable: "entry group cap: state=not_applicable". No markup; never raises."""
    try:
        if not isinstance(read, dict):
            return f"entry group cap: state=unread reason={_DIDNT_COMPLETE}"
        st = read.get("state")
        if st == "not_applicable":
            return "entry group cap: state=not_applicable"
        if st != "ok":
            why = read.get("reason")
            why = why if isinstance(why, str) and why else _DIDNT_COMPLETE
            return f"entry group cap: state=unread reason={why}"
        cap = read.get("cap")
        cap = cap if group_cap._real(cap) else GROUP_CEILING
        comps = _lst(read.get("components"))
        parts = []
        for i in _lst(read.get("groups")):
            if not (isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(comps)):
                continue
            c = comps[i]
            names = "+".join(str(t) for t in _lst(c.get("tickers")))
            lo = c.get("lo")
            if not group_cap._real(lo):
                parts.append(f"{names} weight_unknown")
            else:
                parts.append(f"{names} {lo:.1f}% " + ("at_cap" if lo >= cap else "under_cap"))
        um = []
        for u in _lst(read.get("unmeasured")):
            if isinstance(u, dict):
                n = u.get("n_returns")
                n = int(n) if group_cap._real(n) else 0
                um.append(f"{u.get('ticker')} ({u.get('reason')}, {_ph(n)})")
        return (f"entry group cap: state=ok as_of={read.get('as_of') or 'n/a'} cap={cap:g}% "
                f"groups={'; '.join(parts) or 'none'} unmeasured={', '.join(um) or 'none'}")
    except Exception:
        return f"entry group cap: state=unread reason={_DIDNT_COMPLETE}"


def held_line(grow) -> "str | None":
    """The cron's held-names line, only when a group bucket has a name: "entry group cap held:
    picks 2 (group), 1 (no decision); adds 1 (group); overflow 1 (group)". Parts with nothing in
    them are left out. None otherwise; never raises."""
    try:
        if not isinstance(grow, dict):
            return None
        parts = []
        for label, key in (("picks", "group_held_picks"), ("adds", "group_held_adds"),
                           ("overflow", "group_held_other")):
            firm, nodec = _bucket_counts(grow.get(key))
            bits = ([f"{firm} (group)"] if firm else []) + ([f"{nodec} (no decision)"] if nodec else [])
            if bits:
                parts.append(f"{label} {', '.join(bits)}")
        return f"entry group cap held: {'; '.join(parts)}" if parts else None
    except Exception:
        return None


def _unread_why(read) -> "str | None":
    """The reason of an unread read, None when the read is not unread (or is not a dict)."""
    if isinstance(read, dict) and read.get("state") == "unread":
        why = read.get("reason")
        return why if isinstance(why, str) and why else _DIDNT_COMPLETE
    return None


def failure_line(payload, wle_payload) -> "str | None":
    """The lane-failure line when the run's group read was unread: Grow Today's own read
    (`payload["diag"]["group_cap"]`, else `payload["entry_context"]["group_read"]`, which a run
    whose brief build failed still carries; the macro precedent) or the Watchlist run's
    (`wle_payload["group_cap"]`; None for the intraday lane, which has none). None otherwise; a
    missing or malformed side is not unread, and a no-decision (unmeasured) is not a failure.
    Never raises."""
    try:
        diag = payload.get("diag") if isinstance(payload, dict) else None
        why = _unread_why(diag.get("group_cap") if isinstance(diag, dict) else None)
        if why is None:
            ec = payload.get("entry_context") if isinstance(payload, dict) else None
            why = _unread_why(ec.get("group_read") if isinstance(ec, dict) else None)
        if why is None:
            why = _unread_why(wle_payload.get("group_cap") if isinstance(wle_payload, dict)
                              else None)
        if why is None:
            return None
        return (f"group_unread: the correlated-group check couldn't run ({why}) — no buy-list, "
                "intraday pick or Watchlist Enter Now this run")
    except Exception:
        return None


# ── the Watchlist card ────────────────────────────────────────────────────────
_WATCHLIST_LABELS = {
    group_cap.CHECK_GROUP: "⛔ Correlated-group cap",
    group_cap.CHECK_GROUP_UNMEASURED: "⏸ No group decision",
    group_cap.CHECK_GROUP_UNREAD: "⏸ No group decision",
}


def watchlist_caution_label(kind) -> "str | None":
    """The heading of the caution box on a Watchlist card the group cap held: "⛔ Correlated-group
    cap" for a firm hold, "⏸ No group decision" for the two no-decision kinds, None for any other
    suppression kind (the page keeps its portfolio-fit labels)."""
    return _WATCHLIST_LABELS.get(kind) if isinstance(kind, str) else None


def _md(text) -> str:
    return str(text).replace("$", "\\$")


def _line(tk: str, it: dict) -> str:
    reason = str(it.get("reason") or "").strip()
    clears = str(it.get("clears_when") or "").strip().rstrip(".")
    line = f"**{tk}** — {reason}"
    if clears:
        line += f" Clears when {clears}."
    return _md(line)


def held_blocks(grow) -> list:
    """[{"title", "lines"}] for Grow Today's group block: "⛔ Correlated-group cap (n)" for a
    firm hold, "⏸ No group decision (n)" for a name the cap could not decide (a weight or a pair
    that can't be measured, or the check could not run). Each line reads "**T** — {reason}
    Clears when {clears_when}." with `$` escaped for markdown. [] when no bucket has a name."""
    if not isinstance(grow, dict):
        return []
    firm, nodec = [], []
    for key in GROUP_BUCKETS:
        for it in _lst(grow.get(key)):
            if not isinstance(it, dict):
                continue
            tk = str(it.get("ticker") or "").strip()
            if not tk:
                continue
            (firm if it.get("check") == group_cap.CHECK_GROUP else nodec).append(_line(tk, it))
    blocks = []
    if firm:
        blocks.append({"title": f"⛔ Correlated-group cap ({len(firm)})", "lines": firm})
    if nodec:
        blocks.append({"title": f"⏸ No group decision ({len(nodec)})", "lines": nodec})
    return blocks

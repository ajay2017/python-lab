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
and the Grow Today pick-hold groups the Home caption names.
"""
from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from stock_analyzer import group_cap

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


def read_from_cache(cache, today, epoch) -> dict:
    """Home's read from `_group_cap_cache`, only when it describes `today` (ET) and the current
    portfolio epoch; otherwise the unread read with Home's "not loaded" reason, so a consumer
    holds with the reason and never decides from a stale or absent read."""
    try:
        if (isinstance(cache, dict) and isinstance(cache.get("read"), dict)
                and epoch is not None
                and cache.get("day") == group_cap._today_date(today).isoformat()
                and cache.get("epoch") == epoch):
            return cache["read"]
    except Exception:
        pass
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
    already held (entry_hold set, or a bear tone) moves nothing."""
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
            keep.append(it)
            continue
        out["group_held_other"].append({
            **it, "gate_id": None, "check": d["check"],
            "reason": d["reason"], "clears_when": d["clears_when"]})
    if "overflow_picks" in grow:
        out["overflow_picks"] = keep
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

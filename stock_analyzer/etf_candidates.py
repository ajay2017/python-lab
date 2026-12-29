"""
ETF new-pick candidate resolution — ETF-support Phase 2b
(`docs/plans/etf-multi-asset-support.md` "Phase 2b" section, owner-approved
2026-09-28). Deliberately a NEW module, not grown inside `daily_briefing.py`
or `etf_scoring.py`, so it carries its own `_GATE_FILES` review history
(matches the established `outage_gate.py`/`coord_freshness.py` pattern).

Phase 2 (`etf_scoring.py`) gave an EXISTING/HELD ETF a real composite verdict.
This module answers the next question — can an ETF become a NEW Grow Today
buy candidate at all — which Phase 2 deliberately left closed. Three owner
decisions are encoded here, baked in exactly as approved, never re-derived:

  D-M (macro scope): block an ETF new-pick on ANY imminent HIGH-impact macro
      event with a non-empty affected-sector set, not just the "__ALL__"
      (FOMC/GDP) sentinel. Same bar the stock new-pick path already applies.
  D-A (unknown AUM): fail CLOSED. `total_assets is None`/NaN at pick time is
      "fund size unknown", not "assume fine" — the opposite default from
      `etf_scoring.etf_aum_thin`'s own awareness-only fail-open-on-unknown
      posture, because this is a different, stricter, hard NEW-PICK gate.
  D-G (same-index duplicates): if ANY member of a registry group (e.g.
      "Broad Market": SPY/VOO/IVV) is already held, every OTHER member of
      that group is screened out too — never suggest "buy VOO" while SPY is
      held.

Pure functions only — no Streamlit/DB imports, mirrors `etf_scoring.py`'s
own style.
"""
from __future__ import annotations

from stock_analyzer.constants import COMPOSITE_STRONG_BUY
from stock_analyzer import asset_type as _asset_type_mod
from stock_analyzer import fund_buy_bar as _fund_buy_bar

# Grow's non-bull-day screen-out text (a text, not a decision value). Exported
# so daily_briefing can compare against the constant, not its own literal.
REASON_BULL_DAYS_ONLY = "bull days only"

# Legacy Grow reasons for the fund_buy_bar data / policy legs (byte-identical to
# the pre-EtfBuyBarSplit texts; the golden in tests/test_etf_candidates.py pins them).
_LEGACY_DATA_REASONS = {
    _fund_buy_bar.LEG_TOTAL_UNREAD: "ETF composite unavailable",
    _fund_buy_bar.LEG_AUM_UNREAD:   "fund size unknown",
    _fund_buy_bar.LEG_AUM_LOW:      "AUM below floor",
    # score_legs' own-fault fallback (a blow-up mid-read). Grow's pre-split fallback was
    # the composite text, and a fund whose read failed must never fall through to a pass.
    _fund_buy_bar.LEG_CHECK_FAILED: "ETF composite unavailable",
}


def resolve_etf_candidates(registry_payload: "dict | None", held_tickers) -> "list[dict] | None":
    """Resolve the `etf_registry` reference-table payload + currently-held
    tickers into the day's ETF new-pick candidate list.

    `registry_payload`: {group_name: [ticker, ...]} — the `etf_registry`
        reference-table payload (owner-editable via ⚙️ App Settings).
        `None` means the registry is offline/unseeded — the caller must
        distinguish "not evaluated this session" (`None`) from "evaluated,
        nothing eligible" (`[]`). Returns `None` right back in that case.
    `held_tickers`: iterable of currently-held tickers, any case.

    Returns a list of two kinds of dict (never mixed into one shape so a
    consumer can branch on `kind`):
      - normal candidate:  {"ticker": <UPPER>, "group": <group name>}
      - D-G screen-out:    {"ticker": <UPPER>, "group": <group name>,
                            "kind": "held_group",
                            "reason": "already hold <held_ticker> (same
                                       <group> exposure)"}

    D-G semantics: a group is skipped ENTIRELY — every OTHER member becomes
    a "held_group" entry — the moment ANY of its members (case-insensitive)
    is already held. The held ticker itself is never a candidate (it isn't
    "new" by definition) and never gets its own "held_group" entry (it's
    simply absent from the output, same as any other held ticker would be).

    Tickers are deduped across groups (a ticker appearing in two groups
    yields at most one candidate/screen-out entry, first group wins by
    payload iteration order — registry groups are not expected to overlap
    in practice, but this keeps the output well-formed if they ever do).
    """
    if registry_payload is None:
        return None

    held_upper = {str(t).strip().upper() for t in (held_tickers or [])}
    out: list[dict] = []
    seen_tickers: set[str] = set()

    for group_name, members in (registry_payload or {}).items():
        member_list = [str(m).strip().upper() for m in (members or []) if str(m).strip()]
        if not member_list:
            continue
        held_members = [m for m in member_list if m in held_upper]
        if held_members:
            # D-G: skip every OTHER member of this group. The held member(s)
            # themselves are not candidates (already owned) and are not
            # emitted as a "held_group" screen-out either — only the NOT-held
            # siblings get that treatment.
            _held_name = held_members[0]
            for m in member_list:
                if m in held_upper:
                    continue
                if m in seen_tickers:
                    continue
                seen_tickers.add(m)
                out.append({
                    "ticker": m,
                    "group":  group_name,
                    "kind":   "held_group",
                    "reason": f"already hold {_held_name} (same {group_name} exposure)",
                })
            continue

        for m in member_list:
            if m in seen_tickers:
                continue
            seen_tickers.add(m)
            out.append({"ticker": m, "group": group_name})

    return out


def held_group_state(ticker, registry, held) -> "dict | None":
    """D-G for ONE fund, for the buy pages (EtfBuyBarSplit): does the owner already hold a
    member of this fund's registry group? Reuses `resolve_etf_candidates`, so a page and
    Grow Today screen the same names for the same reason.

    `registry` is None when the surface does not carry the registry (not wired), else
    ``{"state": "ok", "payload": {group: [tickers]}}`` or ``{"state": "unread", "why": str}``.
    `held` is an iterable of held tickers, any case (include unpriced holdings: a holding
    the book couldn't price is still held).

    Returns None (not wired), ``{"state": "unread", "why": str}`` (the registry couldn't be
    read, or the input is malformed: fail closed, never "clear"), ``{"state": "held_group",
    "held": <first held member>, "group": <group name>}``, or ``{"state": "clear"}`` (the fund
    is in no group, or its group has no held member). Never raises."""
    why = "the fund list couldn't be read"
    try:
        if registry is None:
            return None
        if not isinstance(registry, dict):
            return {"state": "unread", "why": why}
        if registry.get("state") != "ok":
            w = registry.get("why")
            return {"state": "unread", "why": w if isinstance(w, str) and w.strip() else why}
        payload = registry.get("payload")
        cands = resolve_etf_candidates(payload, held)
        if cands is None:
            return {"state": "unread", "why": why}
        tk = str(ticker).strip().upper()
        for c in cands:
            if c.get("kind") == "held_group" and c.get("ticker") == tk:
                held_upper = {str(t).strip().upper() for t in (held or [])}
                raw_members = payload.get(c["group"])
                members = [str(m).strip().upper()
                           for m in (raw_members if raw_members is not None else [])
                           if str(m).strip()]
                first = next((m for m in members if m in held_upper), None)
                if first is None:
                    return {"state": "unread", "why": why}
                return {"state": "held_group", "held": first, "group": c["group"]}
        return {"state": "clear"}
    except Exception:
        return {"state": "unread", "why": why}


def etf_newpick_eligible(bundle: "dict | None", tone: str) -> "tuple[bool, str | None]":
    """Is `bundle` (a `bundle_loader.load_bundle` result for an ETF registry
    candidate) eligible to become a NEW Grow Today pick today?

    Checks run in this exact order, first failure wins — data-integrity
    checks before policy checks, matching the stock new-pick path's own
    ordering convention (staleness/fundamentals/composite gates all run
    before the sector-unknown abstention there too):

      1. bundle falsy                          -> "ETF data unavailable"
      2. asset_type != ETF                      -> "not classified as an ETF"
      3. stale_as_of is not None                -> "prices served from stale cache"
      4. not etf_available                      -> "expense ratio unknown"
      5. not t_available (default True)         -> "technical trend unmeasured"
         (the ETF composite is half technical; too little price history
         leaves a neutral-ish leg inside etf_total — fails open on a
         legacy bundle with no flag)
      6. etf_total missing/non-finite           -> "ETF composite unavailable"
      7. total_assets missing/NaN (D-A)         -> "fund size unknown"
         total_assets < ETF_AUM_THIN_FLOOR_USD  -> "AUM below floor"
         (strict "<", mirrors etf_aum_thin — a value exactly AT the floor passes)
      8. tone != "bull"                         -> REASON_BULL_DAYS_ONLY ("bull days only")
      9. etf_total < COMPOSITE_STRONG_BUY       -> "composite {x} below {y}"
     10. otherwise                              -> (True, None)

    Legs 1-5 are inline here. Legs 6-9 come from `fund_buy_bar` (`score_legs`
    for 6, 7 and 9, `up_day_leg` for 8), the one fund bar every buy surface
    reads (EtfBuyBarSplit); this function maps them back to the legacy reason
    texts above and keeps the order total -> AUM -> tone -> score.
    """
    if not bundle:
        return False, "ETF data unavailable"

    if bundle.get("asset_type") != _asset_type_mod.ASSET_TYPE_ETF:
        return False, "not classified as an ETF"

    if bundle.get("stale_as_of") is not None:
        return False, "prices served from stale cache"

    if not bundle.get("etf_available"):
        return False, "expense ratio unknown"

    if not bundle.get("t_available", True):
        _tb = bundle.get("t_bars")
        return False, (
            f"technical trend unmeasured ({_tb} bars)" if _tb is not None
            else "technical trend unmeasured"
        )

    # Legs 6-9 (composite readable, fund size, up day, composite bar) come from
    # fund_buy_bar, the one fund bar every buy surface reads (EtfBuyBarSplit).
    # The reason strings below are Grow's legacy texts, unchanged, and the order
    # stays total -> AUM -> tone -> score.
    s = _fund_buy_bar.score_legs(bundle)
    if s["state"] == "not_fund":  # reached only by a non-dict mapping bundle; fail closed
        return False, "not classified as an ETF"
    # Structural refusal: anything that is not "clear" or a policy "hold" (an unread leg, a
    # fallback leg, a state this code does not know) refuses, and so does every "hold" that is
    # not the score leg (the AUM floor, or a hold leg this code does not know: it never falls
    # through to a pass). Only the score hold waits for the up-day leg (Grow's order is
    # total -> AUM -> tone -> score).
    if s["state"] not in ("clear", "hold") or (
            s["state"] == "hold" and s["leg"] != _fund_buy_bar.LEG_SCORE):
        return False, _LEGACY_DATA_REASONS.get(s["leg"], "ETF composite unavailable")

    if _fund_buy_bar.up_day_leg(tone)["state"] != "clear":
        return False, REASON_BULL_DAYS_ONLY

    if s["leg"] == _fund_buy_bar.LEG_SCORE:
        return False, f"composite {s['values']['total']:.1f} below {COMPOSITE_STRONG_BUY}"

    return True, None


def etf_macro_block_reason(macro_blocked_sectors: set, macro_block_reasons: dict) -> "str | None":
    """[D-M] Decide on SET MEMBERSHIP only, never on whether a reason string
    happens to be truthy — the stock new-pick path's own `if _macro_block:`
    check fails OPEN if the resolved reason text is empty; this function must
    fail CLOSED instead (a non-empty blocked-sector set always blocks,
    regardless of whether a human-readable reason was recorded for it).

    - `"__ALL__"` in `macro_blocked_sectors` -> the FOMC/GDP all-sector
      sentinel; returns the recorded reason, or a generic fallback if the
      reason text is itself empty/missing.
    - `macro_blocked_sectors` non-empty (no `"__ALL__"`) -> a deterministic
      sector-keyed event (e.g. CPI/NFP-class); returns the reason for the
      alphabetically-first blocked sector if recorded, else a generic
      fallback naming every blocked sector.
    - empty set -> None (no macro block).
    """
    if "__ALL__" in (macro_blocked_sectors or set()):
        return (macro_block_reasons or {}).get("__ALL__") or "imminent all-sector macro event"

    if macro_blocked_sectors:
        _sorted = sorted(macro_blocked_sectors)
        _first = _sorted[0]
        _reason = (macro_block_reasons or {}).get(_first)
        if _reason:
            return _reason
        return f"imminent high-impact macro event affecting {_sorted}"

    return None

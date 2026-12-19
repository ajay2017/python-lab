"""Sector coverage decisions for SectorSetInApp (docs/plans/sector-set-in-app.md,
sections 3-4, chunk C3): what 🩺 System Trust ⑦ says about held names that are
not on the curated `portfolio.TICKER_SECTORS` map, the failed-read notice, the
Remove confirm, the 📒 Log Trade prompt, the write-error sentences and the
weight preview. `app.py` only renders what these functions return.

Pure: no Streamlit, no database, no network. Plain text only (no HTML, no
Markdown): the caller escapes at the HTML sink, or renders through `st.*`.
Every "35%" / "60%" in a sentence is formatted from `constants.SECTOR_CEILING`
/ `constants.MACRO_BROAD_EXPOSURE_PCT` at call time, never written as a literal.
Times are America/New_York wall clocks.

Categories (`classify_held`), per plan section 4:
    curated                 on the map, no owner row
    curated_owner_agree     on the map, the owner row says the same (warn-free)
    curated_owner_disagree  on the map, the owner row says something else (warn)
    owner                   not on the map, the owner set a curated sector
    translated              no owner row; the provider label is, or translates to, a curated sector (warn)
    raw                     no owner row; the provider label is not one of the app's sectors (warn)
    other                   no owner row; no usable provider label (warn)
    fund                    a fund: it can't be given one sector (info only, never warns)
    owner_invalid           an owner row whose label is not a curated sector (ignored by the
                            resolver; warn)
"""
from __future__ import annotations

import math
from typing import Callable, Mapping, Optional

from stock_analyzer import constants as _c
from stock_analyzer import industry_suggest, owner_sectors
from stock_analyzer.broker_qty_check import snapshot_label as _et_label
from stock_analyzer.market_time import ET as _ET
from stock_analyzer.sector_vocab import CURATED_SECTORS, is_not_a_sector, to_curated

ALL_CATEGORIES = frozenset({
    "curated", "curated_owner_agree", "curated_owner_disagree", "owner",
    "translated", "raw", "other", "fund", "owner_invalid",
})
WARN_CATEGORIES = frozenset({
    "translated", "raw", "other", "curated_owner_disagree", "owner_invalid",
})

_LIST_CAP = 15          # display cap on a name list (same as the old ⑦ row); not a decision value

_SET_VIA_LABEL = {"system_trust": "System Trust", "log_trade": "Log Trade"}


# ── small helpers ────────────────────────────────────────────────────────────
def _norm(ticker) -> str:
    return "" if ticker is None else str(ticker).strip().upper()


def _pct(x) -> str:
    """35.0 -> "35%", 37.5 -> "37.5%"."""
    return f"{float(x):g}%"


def _ceiling() -> str:
    return _pct(_c.SECTOR_CEILING)


def _macro_broad() -> str:
    return _pct(_c.MACRO_BROAD_EXPOSURE_PCT)


def _poss(sector: str) -> str:
    """"Semiconductors'" / "Energy's"."""
    return f"{sector}'" if sector.endswith("s") else f"{sector}'s"


def _names(names, cap: int = _LIST_CAP) -> str:
    names = list(names)
    shown = ", ".join(names[:cap])
    if len(names) > cap:
        shown += f" +{len(names) - cap} more"
    return shown


def _and(items) -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _fallback(provider_sector) -> tuple[str, str]:
    """(category, sector) the resolver gives an UNSET uncurated name from its
    provider label: `portfolio.resolve_sector`'s chain after the owner step."""
    if is_not_a_sector(provider_sector):
        return "other", _c.UNCLASSIFIED_SECTOR
    cur = to_curated(provider_sector)
    if cur:
        return "translated", cur
    return "raw", str(provider_sector).strip()


def _clean_label(label) -> Optional[str]:
    return None if is_not_a_sector(label) else str(label).strip()


def _clean_industry(industry) -> Optional[str]:
    if industry is None:
        return None
    s = str(industry).strip()
    return s or None


def _is_curated(ticker, curated) -> bool:
    if isinstance(curated, Mapping):
        return bool(curated.get(_norm(ticker)))
    return bool(curated)


# ── 1. classify ──────────────────────────────────────────────────────────────
def classify_held(held_tickers, *, asset_types, provider_labels, owner_snap, curated) -> list:
    """One entry per held ticker, plus one per owner row that is not held.

    held_tickers     iterable of tickers (normalised strip + upper; blanks dropped).
    asset_types      {TICKER: holdings "Asset Type"}; absent reads "stock" (fail-safe).
    provider_labels  {TICKER: {"sector": str|None, "industry": str|None,
                     optional "asset_type"}}; a missing name reads as no label.
    owner_snap       `owner_sectors.Snapshot`; a None `owner_map` (no copy) applies no owner row.
    curated          the `portfolio.TICKER_SECTORS` mapping.

    Entry: {ticker, category, resolved_sector, provider_sector, provider_industry,
    owner_sector, suggestion, held}. `resolved_sector` is what the resolver gives
    the name (None for a not-held owner row with an unusable label). `suggestion`
    is `industry_suggest.suggest(industry)` and only for a setter-eligible name
    (not on the map, no owner row, not a fund). Held entries come first, each
    group sorted by ticker."""
    held = sorted({t for t in (_norm(x) for x in (held_tickers or ())) if t})
    held_set = set(held)
    assets = {_norm(k): v for k, v in (asset_types or {}).items()}
    labels = {_norm(k): v for k, v in (provider_labels or {}).items()}
    owner_map = owner_snap.owner_map if owner_snap is not None else None
    owner_map = owner_map if owner_map is not None else {}
    out: list = []

    for tk in held:
        cur = curated.get(tk)
        own = owner_map.get(tk)
        pl = labels.get(tk)
        pl = pl if isinstance(pl, Mapping) else {}
        p_sec = _clean_label(pl.get("sector"))
        p_ind = _clean_industry(pl.get("industry"))
        suggestion = None
        if cur:
            category = ("curated" if own is None
                        else "curated_owner_agree" if own == cur
                        else "curated_owner_disagree")
            resolved = cur
        else:
            fb_cat, fb_sector = _fallback(pl.get("sector"))
            if own is not None:
                if own in CURATED_SECTORS:
                    category, resolved = "owner", own
                else:
                    category, resolved = "owner_invalid", fb_sector
            elif owner_sectors.is_fund(assets.get(tk), pl.get("asset_type")):
                category, resolved = "fund", fb_sector
            else:
                category, resolved = fb_cat, fb_sector
                suggestion = industry_suggest.suggest(p_ind)
        out.append({
            "ticker": tk, "category": category, "resolved_sector": resolved,
            "provider_sector": p_sec, "provider_industry": p_ind,
            "owner_sector": own, "suggestion": suggestion, "held": True,
        })

    for tk in sorted(t for t in owner_map if t not in held_set):
        own = owner_map[tk]
        cur = curated.get(tk)
        if cur:
            category = "curated_owner_agree" if own == cur else "curated_owner_disagree"
            resolved = cur
        elif own in CURATED_SECTORS:
            category, resolved = "owner", own
        else:
            category, resolved = "owner_invalid", None
        out.append({
            "ticker": tk, "category": category, "resolved_sector": resolved,
            "provider_sector": None, "provider_industry": None,
            "owner_sector": own, "suggestion": None, "held": False,
        })
    return out


def provider_labels_for(held_tickers, *, curated, held_data, cache_loader: Callable) -> dict:
    """{TICKER: {"sector", "industry"[, "asset_type"]}} for the held names NOT on
    the map (a curated name needs no provider label). A held name's loaded
    bundle (`held_data[T]`, the app's `_last_held_data`) is read first; when its
    sector is not usable the sector cache (`cache_loader(T)`, e.g.
    `db.load_sector_cache`: sector only) fills the sector in. A name with no
    bundle gets the cache sector and industry None. A raising loader reads as
    no label. `held_data=None` (cron: no bundles) goes straight to the cache."""
    out: dict = {}
    data = {_norm(k): v for k, v in held_data.items()} if isinstance(held_data, dict) else {}
    for tk in sorted({t for t in (_norm(x) for x in (held_tickers or ())) if t}):
        if tk in curated:
            continue
        bundle = data.get(tk)
        bundle = bundle if isinstance(bundle, dict) else {}
        sector = bundle.get("sector")
        if is_not_a_sector(sector):
            try:
                sector = cache_loader(tk)
            except Exception:
                sector = None
            if is_not_a_sector(sector):
                sector = None
        entry = {"sector": sector, "industry": bundle.get("industry") or None}
        if bundle.get("asset_type") is not None:
            entry["asset_type"] = bundle.get("asset_type")
        out[tk] = entry
    return out


def asset_types_from_df(holdings_df) -> dict:
    """{TICKER: Asset Type} from a holdings frame ({} when it has no such columns)."""
    try:
        if holdings_df is None or "Asset Type" not in holdings_df.columns \
                or "Ticker" not in holdings_df.columns:
            return {}
        return {_norm(t): a for t, a in zip(holdings_df["Ticker"], holdings_df["Asset Type"]) if _norm(t)}
    except Exception:
        return {}


# ── 2. the ⑦ row ─────────────────────────────────────────────────────────────
def _raw_quoted(entries) -> list:
    return [f'{e["ticker"]} ("{e["provider_sector"] or e["resolved_sector"]}")' for e in entries]


def _warn_sentences(entries) -> str:
    """The warn part of the ⑦ detail (screens 1 and 4b of the mockup, plus ignored rows)."""
    parts: list = []
    held = [e for e in entries if e["held"]]
    translated = [e for e in held if e["category"] == "translated"]
    raw = [e for e in held if e["category"] == "raw"]
    other = [e for e in held if e["category"] == "other"]
    missing = sorted(e["ticker"] for e in translated + raw + other)
    if missing:
        parts.append(f"{len(missing)} held ticker(s) are not on the app's sector map: {_names(missing)}.")
    for e in translated:
        parts.append(f"{e['ticker']} counts as {e['resolved_sector']} from Yahoo's label. "
                     "Setting it keeps it there if Yahoo's label changes.")
    if raw:
        quoted = _raw_quoted(raw)
        if len(raw) == 1:
            subject, verb = "it", "is"
        else:
            subject, verb = "each", "is"
        parts.append(
            f"{_and(quoted)}: Yahoo's label isn't one of the app's sectors, so {subject} {verb} a one-name "
            f"bucket for the {_ceiling()} sector cap and is held back from new buys before a sector-keyed macro event.")
    if other:
        nm = _names(sorted(e["ticker"] for e in other))
        parts.append(f'{nm}: no sector label from Yahoo, so '
                     f'{"it counts" if len(other) == 1 else "each counts"} as "{_c.UNCLASSIFIED_SECTOR}" '
                     "and is always held back from new buys.")
    for e in entries:
        if e["category"] == "curated_owner_disagree":
            parts.append(disagree_text(e["ticker"], e["resolved_sector"], e["owner_sector"]))
    for e in entries:
        if e["category"] == "owner_invalid":
            parts.append(f'{e["ticker"]}: your saved sector "{e["owner_sector"]}" is no longer one of the '
                         "app's sectors, so it is ignored. Remove it and set a new one.")
    return " ".join(parts)


def _ok_sentences(entries) -> str:
    held = [e for e in entries if e["held"]]
    funds = sorted(e["ticker"] for e in held if e["category"] == "fund")
    stocks = [e for e in held if e["category"] != "fund"]
    on_map = [e for e in stocks if e["category"] in ("curated", "curated_owner_agree")]
    set_by_you = sorted(e["ticker"] for e in stocks if e["category"] == "owner")
    agree = sorted(e["ticker"] for e in entries if e["held"] and e["category"] == "curated_owner_agree")
    kept_not_held = sorted(e["ticker"] for e in entries if not e["held"])
    text = f"all {len(stocks)} held ticker(s) have a sector: {len(on_map)} on the app's map"
    if set_by_you:
        text += f", {len(set_by_you)} set by you ({_names(set_by_you)})"
    text += "."
    if agree:
        text += (f" {_names(agree)} {'is' if len(agree) == 1 else 'are'} now on the app's map "
                 "(your matching entry can be removed).")
    if funds:
        text += (f" Not counted: {_names(funds)}, "
                 + ("a fund whose sectors come from its holdings." if len(funds) == 1
                    else "funds whose sectors come from their holdings."))
    if kept_not_held:
        text += f" Also kept: your setting for {_names(kept_not_held)} (not held)."
    return text


def check_row(entries, owner_snap, held_known: bool) -> dict:
    """The ⑦ finding, in the existing `data_maintenance` row shape.

    severity   held unknown -> "unknown"; the owner copy's status is not "ok"
               ("stale_copy" / "no_copy" / "not_loaded") -> "unknown", NEVER "ok"
               (nothing here could say the settings were applied); else "warn"
               when any entry is a warn category, else "ok". A fund is info only
               and never warns (owner decision U5, 2026-12-19).
    count      the number of warn entries (absent when held is unknown)."""
    key, label = "unmapped_sectors", "Held tickers with no curated sector"
    if not held_known:
        return {"key": key, "label": label, "severity": "unknown",
                "detail": "holdings couldn't be read, so sector coverage wasn't checked"}
    entries = list(entries or [])
    warn = [e for e in entries if e["category"] in WARN_CATEGORIES]
    count = len(warn)
    status = owner_sectors.status(owner_snap)
    if status != "ok":
        if status == "stale_copy":
            when = _et_label(owner_snap.good_read_at) or "an earlier time"
            detail = (f"your own sector settings couldn't be read just now; the copy read at {when} was "
                      "used, so sector coverage wasn't fully checked")
        elif status == "no_copy":
            detail = ("your own sector settings couldn't be read and there is no earlier copy, so sector "
                      "coverage wasn't checked: each name not on the app's map falls back to Yahoo's label")
        else:
            detail = "your own sector settings haven't been read yet, so sector coverage wasn't checked"
        names = sorted(e["ticker"] for e in entries
                       if e["held"] and e["category"] in ("translated", "raw", "other"))
        if names:
            detail += f". Not on the app's map: {_names(names)}"
        return {"key": key, "label": label, "severity": "unknown", "detail": detail, "count": count}
    if warn:
        return {"key": key, "label": label, "severity": "warn",
                "detail": _warn_sentences(entries), "count": count}
    return {"key": key, "label": label, "severity": "ok",
            "detail": _ok_sentences(entries), "count": 0}


# ── 3. the failed-read notice ────────────────────────────────────────────────
def _clock(dt, now_et) -> str:
    """"9:41 AM ET" when `dt` is today in ET, else "Fri Dec 18, 3:58 PM ET"; "" when unreadable."""
    label = _et_label(dt)
    if not label:
        return ""
    try:
        if dt.astimezone(_ET).date() == now_et.astimezone(_ET).date():
            return label.split(", ", 1)[1]
    except Exception:
        pass
    return label


def failed_read_notice(owner_snap, in_scope, fallback_by_ticker, now_et) -> Optional[str]:
    """Mockup 4a. None when the settings read fine / were never attempted, or when
    no uncurated name is in scope on this surface.

    stale_copy  the first form: the earlier copy is in use, with its read time
                (a date too when the read wasn't today in ET) and the in-scope
                names it places.
    no_copy     the second form: each in-scope name's fallback, from
                `fallback_by_ticker` = {T: a `classify_held` entry} (read: category,
                resolved_sector, provider_sector)."""
    status = owner_sectors.status(owner_snap)
    if status not in ("stale_copy", "no_copy"):
        return None
    scope = sorted({t for t in (_norm(x) for x in (in_scope or ())) if t})
    if not scope:
        return None
    if status == "stale_copy":
        when = _clock(owner_snap.good_read_at, now_et) or "an earlier time"
        placed = [f"{t} {owner_sectors.lookup(t, owner_snap.owner_map)}" for t in scope
                  if owner_sectors.lookup(t, owner_snap.owner_map)]
        tail = f" ({', '.join(placed)})" if placed else ""
        return (f"Your own sector settings couldn't be read just now. "
                f"The app is using the copy it read at {when}{tail}.")
    fb = {_norm(k): v for k, v in (fallback_by_ticker or {}).items()}
    translated, raw, other = [], [], []
    for t in scope:
        e = fb.get(t)
        e = e if isinstance(e, Mapping) else {}
        cat = e.get("category")
        if cat == "translated":
            translated.append(f"{t} counts as {e.get('resolved_sector') or e.get('sector')} from Yahoo's label")
        elif cat == "raw":
            raw.append(f'{t} ("{e.get("provider_sector") or e.get("label") or e.get("resolved_sector")}")')
        elif cat == "other":
            other.append(t)
    segs = list(translated)
    if raw:
        segs.append(f"{_and(raw)} {'is a one-name bucket' if len(raw) == 1 else 'are one-name buckets'} again "
                    "and held back before a sector-keyed macro event")
    if other:
        segs.append(f"{_and(other)} {'has' if len(other) == 1 else 'have'} no Yahoo label and "
                    f"{'is' if len(other) == 1 else 'are'} held back from new buys")
    head = "Your own sector settings couldn't be read, and there is no earlier copy."
    if not segs:
        return head + " Names not on the app's map fall back to Yahoo's label."
    return head + " Each name falls back to Yahoo's label: " + "; ".join(segs) + "."


# ── 4. the Remove confirm ────────────────────────────────────────────────────
def remove_confirm_text(ticker, owner_sector, fallback_category, fallback_sector) -> str:
    """Mockup screen 2: what removing `ticker`'s owner-set sector changes.

    fallback_category / fallback_sector: where the name lands without the entry
    ("curated" now on the map; "translated" + its curated sector; "raw" + the raw
    Yahoo label; "other"). Any other category gets a generic, still honest, text."""
    tk = _norm(ticker)
    own = str(owner_sector)
    cat = fallback_category
    drop = (f"{_poss(own)} share drops by {tk}'s weight, "
            f"so a cap or macro check on {own} can loosen.")
    if cat == "curated":
        return (f"Remove your entry for {tk} ({own})? {tk} is on the app's map now, so your entry no longer "
                "changes anything: the app's map decides. Removing it only tidies this list.")
    head = f"Remove {tk}'s sector ({own})? "
    if cat == "translated" and fallback_sector:
        fb = str(fallback_sector)
        if fb == own:
            return head + f"{tk} goes back to {fb} from Yahoo's label; nothing else changes today."
        return (head + f"{tk} goes back to {fb} from Yahoo's label. {_poss(own)} share drops by {tk}'s weight "
                f"and {_poss(fb)} share rises by it, so a cap or macro check on {own} can loosen "
                f"and one on {fb} can tighten.")
    if cat == "raw":
        label = f' "{fallback_sector}"' if fallback_sector else ""
        return (head + f"{tk} goes back to Yahoo's label{label}: a one-name bucket for the {_ceiling()} "
                "sector cap, held back from new buys before a sector-keyed macro event. " + drop)
    if cat == "other":
        return (head + f'{tk} goes back to "{_c.UNCLASSIFIED_SECTOR}" (Yahoo gave no sector label): '
                "held back from new buys. " + drop)
    return head + f"{tk} goes back to whatever Yahoo's label gives. " + drop


# ── 5. the Log Trade prompt ──────────────────────────────────────────────────
def suggest_note(ticker, industry, suggestion) -> str:
    """The line under a setter's dropdown (mockup screens 1 and 3)."""
    tk = _norm(ticker)
    ind = _clean_industry(industry)
    if suggestion:
        return (f'Suggested from Yahoo\'s industry "{ind}" (every name on the app\'s map with that industry '
                f"is in {suggestion}). Nothing is saved until you press Set sector.")
    if ind is None:
        return f"No suggestion: Yahoo gave no industry for {tk}. Pick the sector that fits what {tk} mainly does."
    if ind.lower() in industry_suggest.NO_SUGGESTION:
        return (f'No suggestion: the app\'s map doesn\'t give Yahoo\'s industry "{ind}" one clear sector. '
                f"Pick the one that fits what {tk} mainly does.")
    return (f'No suggestion: Yahoo\'s industry "{ind}" isn\'t one the app has a rule for. '
            f"Pick the one that fits what {tk} mainly does.")


def log_trade_prompt(action, ticker, *, curated, owner_snap, fund: bool, provider) -> Optional[dict]:
    """Mockup screen 3, shown above the Log Trade form (never inside it).

    None for a SELL (anything but BUY), a name on the map (`curated` is the
    `TICKER_SECTORS` mapping, or a bool), a name that already has an owner row
    (any label: an insert would be refused), or a fund.

    `provider` None = no usable bundle (nothing to say about Yahoo's label) ->
    {"text", "setter": False}: set it later on 🩺 System Trust ⑦. The same when
    the owner copy is unavailable (`owner_snap.owner_map` is None): whether a
    row exists can't be known, so no setter is offered.
    Otherwise {"text", "setter": True, "suggestion", "suggest_note"}, with
    `provider` = {"sector", "industry"}."""
    if str(action or "").strip().upper() != "BUY":
        return None
    tk = _norm(ticker)
    if not tk or fund or _is_curated(tk, curated):
        return None
    owner_map = owner_snap.owner_map if owner_snap is not None else None
    if owner_map is not None and tk in owner_map:
        return None
    later = "later on 🩺 System Trust ⑦."
    if owner_map is None:
        return {"text": f"{tk} is not on the app's sector map. Your own sector settings couldn't be read, "
                        f"so set its sector {later}", "setter": False}
    if provider is None:
        return {"text": f"{tk} is not on the app's sector map. You can set its sector {later}", "setter": False}
    category, sector = _fallback(provider.get("sector"))
    now_or_later = f"You can set its sector now, or {later}"
    if category == "translated":
        text = (f"{tk} is not on the app's sector map; it counts as {sector} from Yahoo's label. "
                "Set it to keep it there.")
    elif category == "raw":
        text = (f'{tk} is not on the app\'s sector map. Yahoo calls it "{sector}", which isn\'t one of the '
                f"app's sectors, so {tk} is a one-name bucket for the {_ceiling()} sector cap and is held back "
                f"from new buys before a sector-keyed macro event. {now_or_later}")
    else:
        text = (f'{tk} is not on the app\'s sector map and Yahoo gave no sector label, so it counts as '
                f'"{_c.UNCLASSIFIED_SECTOR}" and is held back from new buys. {now_or_later}')
    industry = _clean_industry(provider.get("industry"))
    suggestion = industry_suggest.suggest(industry)
    return {"text": text, "setter": True, "suggestion": suggestion,
            "suggest_note": suggest_note(tk, industry, suggestion)}


# ── 6. other wording ─────────────────────────────────────────────────────────
def loosening_caption() -> str:
    """The "setting a sector can loosen checks" caption under every setter (mockup screen 1)."""
    return ("Setting a sector can loosen checks as well as tighten them. A held-back name becomes buyable "
            "before macro events, and the macro check then follows the sector you pick, so a wrong sector "
            f"checks the wrong events. The name's weight joins that sector for the {_ceiling()} sector cap. "
            "For a macro event, the added weight can lift the book's exposure past "
            f"{_macro_broad()}, which turns a sized pre-event trim into a watch-only note. "
            "Pick what the company mainly does.")


def fund_info_text(ticker) -> str:
    """Mockup 4c."""
    return (f"{_norm(ticker)} is a fund. A fund's sectors come from its holdings, "
            "so it can't be given one sector here.")


def disagree_text(ticker, curated_sector, owner_sector) -> str:
    """Mockup 4b: the map and the owner's entry disagree; the map wins."""
    tk = _norm(ticker)
    return (f"{tk}: the app's map now says {curated_sector}; you set {owner_sector}. The map wins, so {tk} "
            f"counts as {curated_sector} everywhere. Your entry is kept until you remove it.")


def set_when_label(row) -> str:
    """The ⑦ table's "Set" column: "Fri Dec 18, 10:30 PM ET · System Trust".
    `row` is an owner row ({created_at (UTC ISO or datetime), set_via, ...}); an
    unreadable time reads "an unknown time"."""
    row = row if isinstance(row, Mapping) else {}
    when = _et_label(row.get("created_at")) or "an unknown time"
    via = row.get("set_via")
    if not via:
        return when
    return f"{when} · {_SET_VIA_LABEL.get(via, str(via).replace('_', ' ').title())}"


_INVALID_REASON_TEXT = {
    "curated": "That name is already on the app's sector map, so it can't be set here.",
    "not_curated_label": "The sector must be one of the app's sectors.",
    "fund": "A fund's sectors come from its holdings, so it can't be given one sector here.",
    "not_held": "Only a name that is held or being bought can be set.",
    "blank_ticker": "A ticker is required.",
    "bad_set_via": "The setting's source isn't valid.",
}


def write_error_text(result) -> str:
    """The sentence for a failed owner-sector write (`db.insert_owner_sector` /
    `db.delete_owner_sector` result: {"ok", "error", "reason"}). "" for a success.
    error: "exists" | "changed" | "readonly" | "invalid" (reason = the
    `owner_sectors.validate_set` code) | "failed"; anything else reads as failed."""
    r = result if isinstance(result, Mapping) else {}
    if r.get("ok"):
        return ""
    err = r.get("error")
    if err == "exists":
        return ("A sector is already saved for this name (another tab or session got there first), so nothing "
                "was changed. Reload to see it.")
    if err == "changed":
        return ("That entry changed or was removed since you opened this page, so nothing was removed. "
                "Reload to see the current entry.")
    if err == "readonly":
        return "This view is read-only, so nothing was saved."
    if err == "invalid":
        why = _INVALID_REASON_TEXT.get(r.get("reason"), "The app refused that sector.")
        return f"{why} Nothing was saved."
    return ("The database didn't confirm the change, so nothing was saved or removed. Try again; if it keeps "
            "failing, check 🩺 System Trust.")


# ── 7. the weight preview (U4) ───────────────────────────────────────────────
def _num(x) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def weight_preview(ticker, chosen_sector, port_df) -> Optional[str]:
    """"<Sector> would go from a% to b% of the book[, above / at the N% sector cap]".

    Basis = `portfolio.sector_exposure`: each sector's share of the SUM of
    "Market Value" over every priced row of `port_df` (`build_portfolio_df` drops
    an unpriced holding, so it is not in the frame and gets no preview), shown to
    one decimal. The name moves from its current "Sector" bucket into
    `chosen_sector`, so the book total is unchanged: a = the chosen sector's
    value WITHOUT this name / total, b = (that + this name's value) / total. The
    cap clause is added when the displayed b is at or above
    `constants.SECTOR_CEILING` (the cap is formatted from the constant).

    The 60% macro clause is deliberately OMITTED: the macro exposure is the sum
    over an event's affected sectors, and which event applies is not in
    `port_df`, so a figure here would be a guess.

    None when: `port_df` is None / empty / lacks Ticker, Sector or Market Value;
    the ticker is not in it; its value is missing or not positive; the total is
    not positive; `chosen_sector` is blank; or the name is ALREADY in the chosen
    sector (nothing would change, so no preview is shown)."""
    tk = _norm(ticker)
    chosen = str(chosen_sector or "").strip()
    if port_df is None or not tk or not chosen:
        return None
    try:
        if port_df.empty or not {"Ticker", "Sector", "Market Value"} <= set(port_df.columns):
            return None
        rows = port_df[["Ticker", "Sector", "Market Value"]].to_dict("records")
    except Exception:
        return None
    total = 0.0
    chosen_value = 0.0
    name_value = None
    name_sector = None
    for r in rows:
        v = _num(r.get("Market Value"))
        if v is not None:
            total += v
        if _norm(r.get("Ticker")) == tk:
            name_value = v if name_value is None else (name_value + (v or 0.0))
            name_sector = r.get("Sector")
        elif v is not None and str(r.get("Sector") or "").strip() == chosen:
            chosen_value += v
    if name_value is None or name_value <= 0 or total <= 0:
        return None
    if str(name_sector or "").strip() == chosen:
        return None
    a = round(chosen_value / total * 100, 1)
    b = round((chosen_value + name_value) / total * 100, 1)
    text = f"{chosen} would go from {a:.1f}% to {b:.1f}% of the book"
    if b > _c.SECTOR_CEILING:
        text += f", above the {_ceiling()} sector cap"
    elif b == _c.SECTOR_CEILING:
        # The buy gates hold new buys AT the cap (`>= SECTOR_CEILING`,
        # daily_briefing ~1170), so exactly-at is worth saying, but not as "above".
        text += f", at the {_ceiling()} sector cap"
    return text

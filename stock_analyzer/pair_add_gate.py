"""G-26 — standing danger-tier correlated pair add-suppression gate.

Pure logic only -- no Streamlit, no DB, no network. Pauses Grow Today's
"add-to-winner" suggestion for the two HELD tickers at
the endpoints of a STANDING danger-tier correlation pair (`"level" ==
"danger"`, i.e. >= CORR_DANGER_PAIRS_THRESHOLD) -- regardless of whether a
PAIR_RISK pair card actually exists for that pair (C4a: that card states
"No trim on this pair"). portfolio.py's own PAIR_RISK builder skips a pair
when either member lacks "Score Available" (a fund/ETF, or a stock
mid-data-outage), so a MISSING pair card must never be read as "the pair is
safe" -- the correlation itself is the trigger here, independent of whether a
pair card could be built for it.

Purely a suppression -- never a trim/sell recommendation. The hard
concentration ceilings (SINGLE_NAME_CEILING, SECTOR_CEILING) are completely
unaffected and stay fully live regardless of this gate's own state.

Checked BEFORE G-25 (cluster_add_gate) in _grow_today's add loop -- a pair that is both a NEW cluster pairing AND already at
standing danger tier records under G-26, never G-25.

G-26 differs from G-25 in one structural way: it is NOT acknowledge/
override-able. There is no "last Structural Scan" baseline to diff against
-- the pause lasts for as long as the pair stays at danger tier and both
names are held. Trimming the weaker name does NOT lift it on its own; only
the correlation itself dropping below danger tier (or no longer holding one
leg) does.

Three-state contract throughout -- NEVER collapse "couldn't check" into
"checked clean":
  - None            -- couldn't check (corr_df/risk_pairs unavailable, or
                       the underlying computation raised).
  - {}              -- checked; nothing held is on a danger-tier pair.
  - populated       -- checked; this is firing.

Gate threshold note (verified fact, do not re-derive): portfolio.py's
diversification_score() stores "corr" ROUNDED to 2dp but sets "level" from
the UNROUNDED correlation -- a 0.799 pair can display as "0.80" yet still be
"warning" tier. This module therefore gates on `pair["level"] == "danger"`
ONLY, never on a numeric `corr >= CORR_DANGER_PAIRS_THRESHOLD` comparison of
its own -- the "level" field already encodes the correctly-rounded
comparison, computed from the unrounded value.

Owner decisions ratified 2026-10-08 (design doc: docs/plans/pair-add-gate.md;
requirements: F-289 + the 2A.3 G-26 row): trigger = the pair itself, not the
emitted PAIR_RISK card;
no acknowledge/override; checked before G-25; no new constants.py value
(reuses CORR_DANGER_PAIRS_THRESHOLD).
"""
from __future__ import annotations

from stock_analyzer import corr_window, portfolio
from stock_analyzer.constants import CORR_MIN_OBS_TRUSTED

_MAX_REASON_LEN = 300  # matches gate_ledger.py's own free-text reason cap


def add_block_map(corr_df, risk_pairs, div_recs, held_tickers, corr_coverage=None) -> "dict | None":
    """Build {TICKER: {"partners": [...], "max_corr": float}} for every HELD
    ticker sitting at the danger-tier end of a pair where BOTH members are
    held.

    None  -- corr_df is None/empty, OR risk_pairs isn't a list, OR
             NOTHING FIRED (the map would be empty) *and* corr_coverage
             names a real n_obs below CORR_MIN_OBS_TRUSTED -- a map that
             DID fire is always returned, never downgraded
             (couldn't check this render -- fail-open: the caller must treat
             this as "couldn't verify," never as "checked, clean").
             FAIL-OPEN REVERSAL, 2026-11-30 (cluster-add-gate.md D4, inherited here;
             entry-holds Batch A1, CorrNoneProceeds): this
             function's contract is unchanged, but its None is no longer allowed to
             let an add proceed. When the caller says the maps were wired
             (`build_daily_briefing(corr_gate_wired=True)`), a None map HOLDS the add
             in Grow Today (`corr_add_unread.decide`, check "corr_unread", no ledger
             row). A caller that doesn't pass the flag (the cron, which never builds
             the maps) keeps the old "not wired" reading.
    {}    -- checked; risk_pairs has no danger-tier pair with both legs held.
    dict  -- checked; this is firing.

    corr_coverage is optional and additive -- portfolio.correlation_coverage()'s
    own dict, passed through unchanged (never `or {}`). This is a THIRD
    "couldn't check" condition alongside the corr_df/risk_pairs guards above:
    when the correlation matrix ran but measured too few shared observations
    to trust (e.g. an entirely-NaN matrix, n_obs==0), this gate must not
    assert "no dangerous pairs" from zero measured data. Omitting
    corr_coverage, or passing None/a non-dict/an n_obs that isn't a real int,
    leaves behaviour completely unchanged from before this parameter
    existed -- this check SUPPRESSES NOTHING on its own; it only stops the
    gate claiming a check it could not actually perform.

    div_recs is diversification_recommendations()'s output (or None when
    that stage itself failed) -- used ONLY to classify each partner's
    trim_call as "named" / "withheld" / "not_named" / "unknown" ("named" = a
    PAIR_RISK card exists for the pair; since C4a that card states "No trim on
    this pair", and the key name is kept). "withheld"
    = a PAIR_RISK_WITHHELD rec exists (the pair's sample is thin/unknown, so
    no trim is recommended; audit A-H2). A None div_recs does
    NOT disable the gate -- the correlation pairing itself (risk_pairs) is
    the trigger, independent of whether a trim card could be built for it.

    Every entry of a non-empty map also carries "sample": "trusted" | "thin" |
    "unknown" (BOOK-WIDE, portfolio.correlation_sample_state(corr_coverage);
    "unknown" when coverage isn't passed) and, when "thin", "n_obs": the
    book-wide fewest shared returns (CorrYoung C3). A tag never drops an entry:
    a thin map that fired is kept, and describe_reason words it as "couldn't be
    measured" (the add stays paused; no finding that the pair moves together).

    Each partner dict: {"partner": TICKER, "corr": float, "trim_call":
    "named"|"withheld"|"not_named"|"unknown", "weaker": TICKER | None}
    (weaker is None for every state but "named").

    Never raises -- any malformed input degrades to None (couldn't verify),
    never a fabricated {}.
    """
    if corr_df is None or getattr(corr_df, "empty", True):
        return None
    if not isinstance(risk_pairs, list):
        return None
    # NOTE: the thin-coverage check is deliberately NOT here. See the return
    # at the bottom -- it may only downgrade an EMPTY map to "couldn't check",
    # never discard a map that actually fired.
    try:
        held = {str(t).upper() for t in (held_tickers or [])}

        # {frozenset({t1, t2}): weaker_ticker} for every PAIR_RISK rec.
        # None means div_recs itself is unavailable -- every match becomes
        # trim_call="unknown", NOT "no pairs have a named trim."
        _named: "dict[frozenset, str | None] | None" = None
        # Pairs whose trim was WITHHELD for a thin/unknown correlation sample
        # (PAIR_RISK_WITHHELD, audit A-H2): the pair is real and still pauses
        # adds here, but no trim call exists to point at.
        _withheld: "set[frozenset]" = set()
        if isinstance(div_recs, list):
            _named = {}
            for rec in div_recs:
                if not isinstance(rec, dict) or rec.get("type") not in ("PAIR_RISK", "PAIR_RISK_WITHHELD"):
                    continue
                _t1 = str(rec.get("t1", "")).upper()
                _t2 = str(rec.get("t2", "")).upper()
                if not _t1 or not _t2:
                    continue
                if rec.get("type") == "PAIR_RISK_WITHHELD":
                    _withheld.add(frozenset((_t1, _t2)))
                    continue
                _named[frozenset((_t1, _t2))] = str(rec.get("weaker", "")).upper() or None

        blocks: "dict[str, dict]" = {}
        for pair in risk_pairs:
            if not isinstance(pair, dict) or pair.get("level") != "danger":
                continue
            a = str(pair.get("t1", "")).upper()
            b = str(pair.get("t2", "")).upper()
            if not a or not b or a not in held or b not in held:
                continue  # both must be held -- never suppressed otherwise
            try:
                corr_ab = float(pair.get("corr"))
            except (TypeError, ValueError):
                continue
            if corr_ab != corr_ab:  # NaN
                continue

            pair_key = frozenset((a, b))
            if _named is None:
                trim_call, weaker = "unknown", None
            elif pair_key in _named:
                trim_call, weaker = "named", _named[pair_key]
            elif pair_key in _withheld:
                trim_call, weaker = "withheld", None
            else:
                trim_call, weaker = "not_named", None

            for this_ticker, other_ticker in ((a, b), (b, a)):
                entry = blocks.setdefault(this_ticker, {
                    "partners": [],
                    "max_corr": corr_ab,
                })
                entry["partners"].append({
                    "partner":   other_ticker,
                    "corr":      corr_ab,
                    "trim_call": trim_call,
                    "weaker":    weaker,
                })
                if corr_ab > entry["max_corr"]:
                    entry["max_corr"] = corr_ab
        # Thin-coverage downgrade, applied ONLY to an empty map.
        #
        # This ordering is load-bearing and was a blocking review finding
        # (2026-10-09). Checking coverage BEFORE building the map discarded
        # maps that genuinely fired: between 2 and 19 overlapping
        # observations `correlation_matrix` returns REAL correlations, so
        # `risk_pairs` can hold a danger-tier pair and this map can be
        # non-empty. Returning None there would have REMOVED a live
        # suppression -- Grow Today saying "add to AAA" while 📡 Signals &
        # Advice shows a PAIR_RISK trim card for the same pair, built from
        # the same `risk_pairs`. Reproduced at n_obs=11 with a real 1.0
        # danger pair.
        #
        # An EMPTY map is the only ambiguous case: "checked, found nothing"
        # and "couldn't measure anything" are indistinguishable there, and
        # on an all-NaN matrix (n_obs == 0) it is the latter. Downgrading
        # only that case suppresses nothing new and fires the existing
        # "couldn't check" caption honestly.
        #
        # Corrected rationale (audit A-H2): removing a possibly-real pause is
        # the FAIL-OPEN direction -- a thin-sample danger pair is exactly the
        # case that must keep pausing adds. The pair is still disclosed, as a
        # withheld trim ("withheld" trim_call), rather than discarded.
        if not blocks:
            _sample = portfolio.correlation_sample_state(corr_coverage)
            if _sample == portfolio.CORR_SAMPLE_THIN:
                return None
            if _sample == portfolio.CORR_SAMPLE_UNKNOWN:
                return blocks  # {} -- unusable coverage is never "thin"
            return blocks      # {} -- trusted sample, genuinely nothing fired
        # A map that fired is kept whole (F-294); it only gains the book-wide
        # sample tag (and n_obs when thin) so the reason can be worded honestly.
        _tag = portfolio.correlation_sample_state(corr_coverage)
        for _entry in blocks.values():
            _entry["sample"] = _tag
            if _tag == portfolio.CORR_SAMPLE_THIN:
                _entry["n_obs"] = int(corr_coverage["n_obs"])
        return blocks
    except Exception:
        return None


def partners_of(entry: "dict | None") -> list:
    """The partner list for ONE add_block_map() entry, always a real list.

    Exists so render sites never need `entry.get("partners") or []` --
    that idiom is the offline-sentinel-collapse class check_antipatterns.py
    blocks, and it would be the wrong shape here anyway: a malformed entry
    should degrade to "no partners to name", not to a falsy value that
    silently reads the same as an empty one. add_block_map() always builds
    `partners` as a list, so this is a defensive accessor, not a sentinel.
    """
    partners = entry.get("partners") if isinstance(entry, dict) else None
    return partners if isinstance(partners, list) else []


def describe_reason(entry: "dict | None") -> str:
    """Build the suppression reason string for ONE held ticker's G-26 block
    entry (an add_block_map() value). <= 300 chars (gate_ledger's own
    free-text cap). Never raises on a malformed entry -- degrades to a
    generic sentence.
    """
    partners = entry.get("partners") if isinstance(entry, dict) else None
    if not isinstance(partners, list):
        partners = []
    if isinstance(entry, dict) and entry.get("sample") == "thin":
        # CorrYoung C3: the pair was read on too few shared returns, so this is
        # a "couldn't be measured" hold, never a finding that they move together.
        _names = ", ".join(sorted({
            str(p.get("partner")).upper() for p in partners
            if isinstance(p, dict) and p.get("partner")
        })) or "its partner"
        _n = entry.get("n_obs")
        if isinstance(_n, int) and not isinstance(_n, bool):
            _count = f"only {_n} shared daily return{'' if _n == 1 else 's'}"
        else:
            _count = "too few shared daily returns"
        return (
            f"Correlation with {_names} couldn't be measured: {_count} "
            f"({CORR_MIN_OBS_TRUSTED} needed). Add paused until it can be; "
            "this is not a finding that they move together, and no trim is "
            "recommended."
        )[:_MAX_REASON_LEN]
    clauses: list[str] = []
    for p in partners:
        _trim = p.get("trim_call") if isinstance(p, dict) else None
        if _trim == "named":
            clauses.append("no trim on this pair (see 📡 Signals & Advice)")
        elif _trim == "withheld":
            # Kept short: three partners must fit under _MAX_REASON_LEN.
            # Neutral on WHY (thin vs unconfirmed): this text is persisted
            # into gate-ledger rows, so it must be true for both states.
            clauses.append(
                "the trim call is withheld (sample too thin or "
                "unconfirmed for a sale)"
            )
        elif _trim == "not_named":
            _partner_raw = p.get("partner", "")
            _partner = str(_partner_raw).upper() if _partner_raw else "the partner"
            # Deliberately does NOT say "right now": Score Available is
            # permanently False for a fund/ETF, so a time-bound phrasing
            # would read as a transient outage on a pair that will never
            # produce a trim card. Covers both causes without guessing
            # which one applies.
            clauses.append(
                f"no trim is named because {_partner}'s conviction isn't "
                "scored (a fund, or a data outage) — paused on the "
                "correlation alone"
            )
        else:  # "unknown" or malformed
            clauses.append("trim-call status couldn't be read this run")
    if not clauses:
        clauses = ["trim-call status couldn't be read this run"]
    text = "; ".join(clauses) + ". This pause adds no recommendation of its own."
    return text[:_MAX_REASON_LEN]


def split_scan_liftable(cluster_blocks: "dict | None", pair_blocks: "dict | None"):
    """Split a G-25 `cluster_add_blocks` map's tickers into those that will
    actually lift once the owner reviews the cluster in 🧬 Structural Scan
    (`liftable`) vs. those that will STAY paused afterward because they also
    sit on a standing G-26 danger-tier pair (`also_pair`).

    Returns (liftable, also_pair), both sorted lists of ticker strings.

    `pair_blocks is None` means G-26 couldn't be checked this render --
    fail-open: every G-25-blocked ticker is reported liftable (we have no
    evidence any of them won't be), and `also_pair` is empty.
    """
    if not cluster_blocks:
        return [], []
    cluster_tickers = set(cluster_blocks.keys())
    if pair_blocks is None:
        return sorted(cluster_tickers), []
    pair_tickers = set((pair_blocks or {}).keys())
    also_pair = cluster_tickers & pair_tickers
    liftable = cluster_tickers - pair_tickers
    return sorted(liftable), sorted(also_pair)


def unchecked_disclosure(
    unchecked: "list | None", pair_checked: bool, cluster_checked: bool,
    corr_coverage: "dict | None" = None,
) -> "str | None":
    """Render-ready disclosure caption for the fail-open correlation blind
    spot shared by G-25 and G-26 (disclosure-only follow-on,
    docs/plans/pair-add-gate.md).

    The defect this discloses is entirely PARTNER-SIDE: an unpriceable
    ticker can never be an add candidate itself (both add lanes iterate
    port_df, which drops a no-price holding), so the real gap is a PRICED,
    add-eligible ticker sitting on a danger/new-cluster pair with an
    unpriceable partner — that partner never enters `corr_df`
    (`portfolio._close_series_map`), so the pairing can never be detected and
    the add proceeds with no disclosure. Fail-closed is not an option (see
    pair_add_gate.py's own module docstring) — this caption is the entire
    remedy: name the gap, suppress nothing.

    `unchecked` is `portfolio.correlation_unchecked()`'s output (passed
    through `grow_today["corr_unchecked"]`). `corr_coverage` (optional,
    CorrYoung C2) gives the reason per name: a holding left out for a short
    history reads "T has only N daily returns of price history (20 needed), so
    its pairs couldn't be checked" ("it has only ..." when it is the one name)
    instead of "price history couldn't be loaded". Three arguments = the old
    behaviour. `pair_checked` /
    `cluster_checked` are the existing `pair_gate_checked` /
    `cluster_gate_checked` render-layer flags — when NEITHER gate was
    checked this run, the existing 🧬/🔗 "couldn't check" captions already
    cover it, so this returns None rather than stacking a third, redundant
    caption.

    Returns
    -------
    None -- neither gate was checked this run (already disclosed elsewhere),
            OR `unchecked == []` (checked, nothing missing).
    str  -- `unchecked is None` (couldn't confirm, but at least one gate DID
            run) -> the generic "couldn't confirm" caption, or, when
            `corr_coverage["left_out"]` names holdings (fewer than 2 were
            counted, so there is no matrix), a sentence naming them with their
            reasons that still says the rest couldn't be confirmed (no "other
            holdings" clause); otherwise names
            up to 5 missing tickers (then "+N more"), singular/plural
            correctly, and never includes a literal `**` or `$`
            (feedback_streamlit_renderer_mismatch — this project has no
            render-mismatch test coverage, so the string itself must stay
            plain).
    """
    if not pair_checked and not cluster_checked:
        return None
    if unchecked == []:
        return None

    both = pair_checked and cluster_checked
    if both:
        _what = "Correlated-pair and new-cluster add-pause checks"
    elif pair_checked:
        _what = "Correlated-pair add-pause check"
    else:
        _what = "New-cluster add-pause check"

    _items = corr_window.left_out_items(corr_coverage)
    if unchecked is None:
        if not _items:
            return (
                "🔍 (couldn't confirm every holding was included in the "
                "correlation add-pause checks this run)"
            )
        # Fewer than 2 holdings were counted (no matrix, no pairs): name the
        # left-out holdings AND keep the fact that the rest couldn't be
        # confirmed. No "checked against your other holdings" clause: nothing was.
        try:
            _lo_names = ", ".join(str(x["ticker"]).strip().upper() for x in _items[:5]) + (
                f" +{len(_items) - 5} more" if len(_items) > 5 else "")
            return (
                f"🔍 The correlation add-pause checks didn't include {_lo_names} "
                f"— {corr_window.unconfirmed_reasons(_items, need=corr_window.need_of(corr_coverage))}; "
                f"couldn't confirm every other holding was included this run."
            )
        except Exception:
            # A malformed left_out entry never breaks Grow Today's render.
            return (
                "🔍 (couldn't confirm every holding was included in the "
                "correlation add-pause checks this run)"
            )

    try:
        tickers = sorted({str(t).upper() for t in unchecked if str(t).strip()})
    except Exception:
        tickers = []
    if not tickers:
        return None

    _shown = tickers[:5]
    _more  = len(tickers) - len(_shown)
    _names = ", ".join(_shown) + (f" +{_more} more" if _more > 0 else "")
    _plural = len(tickers) > 1
    # Subject pronoun ("it couldn't be priced") vs. object pronoun ("pairing
    # involving it/them") vs. the final clause, which names the ticker(s)
    # again when singular ("AAPL is uncorrelated") but switches to a plain
    # pronoun when plural ("they are uncorrelated") rather than repeating a
    # 5+N-ticker list a second time.
    _subject = "their" if _plural else "its"
    _object  = "them" if _plural else "it"
    _final   = "they are" if _plural else f"{_names} is"

    _short = {}
    try:
        _short = {str(x["ticker"]).strip().upper(): int(x["n_returns"])
                  for x in _items if x.get("reason") == "short_history"}
    except Exception:
        _short = {}
    _young = [t for t in tickers if t in _short]
    if _young:
        _rest = [t for t in tickers if t not in _short]
        _why = corr_window.short_history_clause(
            [{"ticker": t, "n_returns": _short[t]} for t in _young],
            need=corr_window.need_of(corr_coverage), of_history=True,
            pronoun=not _rest and len(_young) == 1,
        )
        if not _rest and len(_young) == 1:
            _final = "it is"   # the sentence already named it
        if _rest:
            _rest_txt = ", ".join(_rest[:5]) + (f" +{len(_rest) - 5} more" if len(_rest) > 5 else "")
            _why += f" and price history couldn't be loaded this run for {_rest_txt}"
            _consequence = f"so no correlated pairing involving {_object} could be detected"
        else:
            _consequence = f"so {_subject} pairs couldn't be checked"
        return (
            f"🔍 {_what} didn't include {_names} — {_why}, {_consequence}. "
            f"Add suggestions were checked against your other holdings only; "
            f"this is not a sign {_final} uncorrelated."
        )

    # "price HISTORY couldn't be loaded", NOT "couldn't be priced" (Opus
    # review, 2026-10-09). _close_series_map also drops a ticker whose bundle
    # DID load but whose history is empty or has no Close column -- such a
    # ticker can still carry a live current_price and show a price elsewhere
    # on Home, so "couldn't be priced" would contradict a number already on
    # screen. The correlation matrix needs the history, not the last price,
    # and that is what this sentence must say.
    return (
        f"🔍 {_what} didn't include {_names} — {_subject} price history "
        f"couldn't be loaded this run, so no correlated pairing involving "
        f"{_object} could be detected. Add suggestions were checked against "
        f"your other holdings only; this is not a sign {_final} uncorrelated."
    )

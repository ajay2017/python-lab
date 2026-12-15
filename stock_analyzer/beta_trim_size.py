"""The beta trim: which ONE position the Tune-up beta card sells (`pick`), how much of it, and the
portfolio beta that leaves (`size`).

Pure; extracted from `risk_advisor.build_risk_advisor_recommendations` (R6 C3,
RecEventsBetaTrimFraction) so the 🔧 beta card and the `rec_events` `beta_trim` history row
read ONE sizing instead of two forks (the history row used to assume a flat 50% sale). The
caller passes in `cap_f` (`BETA_TRIM_MAX_FRACTION`) and `target` (`PORTFOLIO_BETA_ELEVATED`); no
threshold lives here except the 0.3 beta floor and the 0.999 book-fraction guard, which are
call-site arithmetic carried over unchanged (not policy values).

B2 C2 (BetaTrimNearBookNoop, owner option (b) 2026-12-09): the PICK is shared too. The card and the
rec_events row used to walk the contributors in beta x weight order and take the first name above
the book's beta, so a large name barely above the book (book 1.38, a big beta 1.39 name) beat a
small, much higher-beta one and produced a trim that changes nothing ("1.38 -> 1.38"). `pick`
ranks the names strictly above the book by weight x (beta - book beta) instead, then `shows_no_change`
turns a trim whose shown drop is 0.00 into no trim at all (display precision, 2 dp: not a new
threshold).

BetaTrimOvershoot (owner decision 2026-12-04, option i): sell the smaller of `cap_f` of the
position and the target-reaching amount, rounded UP to whole shares so it still reaches the
target. The cap is judged on whole shares (the floored cap count), inclusive: a target that
needs exactly the capped share count is a to-target trim; one share more is the capped trim.
"""
from __future__ import annotations

import math

from stock_analyzer import trim_sizing as _trim_sizing
from stock_analyzer.beta_repair import dollars_to_target_trim, expected_beta_after_trim


def pick(contribs, book_beta, bought_today) -> dict:
    """The name the beta trim lands on.

    contribs      one dict per holding with a measured beta > 0 and a weight > 0: `ticker`,
                  `beta` (the UNROUNDED beta), `weight` (percent of the book); optionally
                  `value` (the rounded beta the card prints) and `market_value`
    book_beta     the portfolio's beta, unrounded
    bought_today  upper-cased tickers with a same-day BUY (never picked, listed instead)

    Candidates are the names whose own beta is strictly above the book's (trimming one at or
    below it would not lower the book's beta). They rank by weight x (beta - book beta), largest
    first, then by higher beta, then by ticker, so one book always gets the same call. A
    candidate bought today is skipped and listed in `excluded_recent` (only when it would
    otherwise have been the pick: the walk stops at the first name that is not bought today).

    Returns {"row": the picked contrib dict | None, "excluded_recent": [{ticker, value, weight,
    market_value}], "n_at_or_below_book": how many contribs sit at or below the book's beta}."""
    cands: list[dict] = []
    n_at_or_below = 0
    for c in contribs or []:
        b = c.get("beta")
        if b is None or not math.isfinite(b):
            continue
        if b <= book_beta:
            n_at_or_below += 1
        else:
            cands.append(c)
    cands.sort(key=lambda c: (-(c["weight"] * (c["beta"] - book_beta)), -c["beta"],
                              str(c["ticker"])))
    bought = {str(t).upper() for t in (bought_today or ())}
    excluded: list[dict] = []
    row = None
    for c in cands:
        if str(c["ticker"]).upper() in bought:
            excluded.append({
                "ticker": c["ticker"],
                "value": c["value"] if "value" in c else round(c["beta"], 2),
                "weight": c["weight"],
                "market_value": c.get("market_value"),
            })
            continue
        row = c
        break
    return {"row": row, "excluded_recent": excluded, "n_at_or_below_book": n_at_or_below}


def shows_no_change(beta, new_beta) -> bool:
    """True when the card's own shown drop is 0.00: the book beta and the beta after the sale
    print the same at 2 dp. Display precision, not a threshold: such a trim is no trim."""
    return f"{beta:.2f}" == f"{new_beta:.2f}"


def size(
    beta, pv, target, position_beta, market_value, weight_pct, price, shares, cap_f,
) -> dict:
    """Size the beta trim of one position.

    beta           portfolio beta (> target; the caller has already decided the card fires)
    pv             portfolio value the beta card is judged on (the dollars-to-target basis)
    target         the beta the trim aims at (PORTFOLIO_BETA_ELEVATED)
    position_beta  the position's own UNROUNDED beta
    market_value   the position's market value, dollars
    weight_pct    the position's weight, percent of the book
    price          share price; None / NaN / <= 0 = no usable price
    shares         held share count (fractional-aware); None / 0 = unknown
    cap_f          the most of the position the card sells (BETA_TRIM_MAX_FRACTION)

    Returns a dict (never None):
      full_trim_dollar / full_trim_within_position / full_trim_pct  what reaching the target
                       takes from this position alone (None / False / None when it can't)
      n_target         whole shares (rounded UP) that reach the target; None without a price
                       or when the target is out of reach within the position
      px_ok            a usable price was given
      to_target        the sale reaches the target within the cap
      tf               the fraction of the position actually sold
      sold_dollars     whole-share dollars sold (None = sized by weight: no price / sub-share)
      trim_shares      whole shares named (None = unknown, 0 = sub-share, no trade sized)
      book_frac        the fraction of the whole book sold
      new_beta         portfolio beta after the sale (2 dp; floored at 0.3; clamped to
                       `target` on a to-target sale)
      beta_drop        beta - new_beta (2 dp)
      trim_dollar      dollars of the sale (whole dollars)
      price / shares   the price and share count the sizing used (shares: None -> 0.0)
    """
    _tw = weight_pct / 100                      # weight as fraction
    _tb_raw = position_beta                      # unrounded: all the math below
    _cap_f = cap_f                               # most of the position the card sells
    _mv = market_value

    # Honest "what would it take to reach target" figure: trimming FURTHER into the SAME
    # position, using its own real beta. Computed BEFORE the sell fraction is chosen: the
    # card sells this amount when it is within the cap, so the sizing below reads it.
    _full_trim_dollar = dollars_to_target_trim(
        current_beta=beta, current_value=pv, target=target, position_beta=_tb_raw,
    )
    _full_trim_within_position = (
        _full_trim_dollar is not None
        and _full_trim_dollar <= _mv
    )
    _full_trim_pct = None
    if _full_trim_dollar is not None and _full_trim_within_position:
        _full_trim_pct = round(_full_trim_dollar / _mv * 100)

    # BetaTrimOvershoot: size the trim at the smaller of the cap and the target-reaching
    # amount, rounded UP to whole shares so it still reaches the target.
    _beta_px     = price
    _beta_sh     = shares or 0.0
    _px_ok       = _beta_px is not None and math.isfinite(_beta_px) and _beta_px > 0
    _to_target   = False
    _sold_dollars = None             # whole-share dollars the card sells (None = by weight)
    _tf          = _cap_f
    _beta_trim_shares = None
    _within      = _full_trim_dollar is not None and _full_trim_within_position
    # whole shares that reach the target (rounded UP), when a price is usable
    _n_target = (max(1, int(math.ceil(_full_trim_dollar / _beta_px - 1e-9)))
                 if (_within and _px_ok) else None)
    if _within:
        if _px_ok and _beta_sh > 0:
            if _n_target <= _trim_sizing.fraction_trim_shares(_beta_sh, _cap_f * 100):
                _to_target = True
                _tf = _n_target / _beta_sh          # the fraction actually sold
                _beta_trim_shares = _n_target
                _sold_dollars = _n_target * _beta_px
        elif _px_ok:                                 # share count unknown
            # the whole-share amount must itself fit under the cap, else the card
            # falls through to the capped trim (a share dearer than the position
            # can never be a to-target sale)
            if _n_target * _beta_px <= _mv * _cap_f + 1e-9:
                _to_target = True
                _beta_trim_shares = _n_target
                _sold_dollars = _n_target * _beta_px
                _tf = _sold_dollars / _mv
        elif _full_trim_dollar <= _mv * _cap_f:      # no usable price: shares unknown
            _to_target = True
            _sold_dollars = _full_trim_dollar
            _tf = _full_trim_dollar / _mv
    if not _to_target:
        # BriefSkipSizeBlind B-C3: the capped trim the card's text names, in whole
        # shares (floor, never round up); None = unknown (no usable price).
        # 0 = a sub-share position: the card sizes no trade. Sized from the
        # SHARE COUNT, never from the dollar figure: that is rounded to
        # whole dollars first, so floor(round(mv * cap) / price) can come out one
        # share short (2 sh @ $271.10 -> 0), and a 0 / short need would read as
        # covered by a smaller Act sell (Opus review 2026-11-26). Same floor as
        # the Act sells it is compared with (trim_sizing.fraction_trim_shares).
        if not _px_ok:
            _beta_trim_shares = None
        elif _beta_sh > 0:
            _beta_trim_shares = _trim_sizing.fraction_trim_shares(_beta_sh, _tf * 100)
        else:
            _beta_trim_shares = int(math.floor(_mv * _tf / _beta_px + 1e-9))
        # BetaTrimOvershoot round 2: the capped headline prices the WHOLE shares it
        # names (trim_shares x price), so its dollars and its new beta describe
        # trim_shares and the "Trimming further" total is always larger than it.
        # No usable price, or a sub-share position (0 sh): by weight, as before.
        if _px_ok and _beta_trim_shares:
            _sold_dollars = _beta_trim_shares * _beta_px
            # the fraction actually sold (the headline label and sell_fraction)
            _tf = (_beta_trim_shares / _beta_sh if _beta_sh > 0
                   else _sold_dollars / _mv)
    # Guard against w_i × f → 1 (would remove >99.9% of portfolio).
    # Whole-share sales (to-target, or capped with a usable price): the sold fraction
    # of the book is sold_dollars / pv, the SAME basis dollars_to_target_trim solved
    # on, so a to-target result is at or under the target up to float error and never
    # depends on the rounded "Weight (%)" column. Only a capped trim with no usable
    # price (or a sub-share one) keeps the weight x fraction basis (sibling: that
    # basis is the rounded Weight (%) column).
    _book_frac = (_sold_dollars / pv) if _sold_dollars is not None else (_tw * _tf)
    if _book_frac > 0.999:
        _new_beta = beta
    else:
        _new_beta = expected_beta_after_trim(
            current_beta=beta, book_fraction_sold=_book_frac, position_beta=_tb_raw,
        )
        # Cannot actually be None here: beta/_tb_raw are both confirmed non-None by the
        # caller and _book_frac <= 0.999 by the guard above (the only other None-producing
        # guards inside expected_beta_after_trim) — belt-and-braces, not a real code path.
        if _new_beta is None:
            _new_beta = beta
    _new_beta    = round(max(float(_new_beta), 0.3), 2)
    if _to_target:
        # float-rounding protection ONLY: the basis matches dollars_to_target_trim
        # (sold_dollars / pv), so the true figure is at or just under the target and this
        # clamp cannot hide a real overshoot.
        _new_beta = min(_new_beta, target)
    _beta_drop   = round(beta - _new_beta, 2)
    _trim_dollar = round(_sold_dollars if _sold_dollars is not None else _mv * _tf)

    return {
        "full_trim_dollar":           _full_trim_dollar,
        "full_trim_within_position":  _full_trim_within_position,
        "full_trim_pct":              _full_trim_pct,
        "n_target":                   _n_target,
        "px_ok":                      _px_ok,
        "to_target":                  _to_target,
        "tf":                         _tf,
        "sold_dollars":               _sold_dollars,
        "trim_shares":                _beta_trim_shares,
        "book_frac":                  _book_frac,
        "new_beta":                   _new_beta,
        "beta_drop":                  _beta_drop,
        "trim_dollar":                _trim_dollar,
        "price":                      _beta_px,
        "shares":                     _beta_sh,
    }

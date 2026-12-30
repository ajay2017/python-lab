"""B-F (lane B, 2026-12-30): re-base the report-day "sell k more" clause when a larger same-name
trim grows the Act Today card (CondClauseNotRebased H, FixedFloorUnreadNoRider M).

The decision (owner Q1-Q4 2026-12-29, lane C sell batch spec 2.11 / 2.12): a grown card states ONE
pre-report target. "More" is (n + k) - D (n + k = the 50% pre-report trim, D = the grown size) and
the leg is dropped, with its report key, below one share. The exit leg is unchanged. The card's
"already sold" rider comes from the WINNING rule, goes last, and appears once.

Cards are built by the real `sell_signal_trim` builders (the fixtures of test_sell_signal_trim) and
grown by the real `act_trim_fold` (`fold` + `apply_payload`). Every percent is read from `constants`.
"""
from __future__ import annotations

import copy
from datetime import date

import pytest

import tests.test_act_trim_fold as AT
import tests.test_sell_signal_trim as ST
from stock_analyzer import act_trim_fold as fold_mod
from stock_analyzer import fixed_trim_session as fts
from stock_analyzer import sell_signal_trim as sst
from stock_analyzer.constants import EARNINGS_WEAK_TRIM_PCT, STOP_PROFIT_LOCK_TRIM_PCT
from stock_analyzer.text_fmt import share_word

pytestmark = pytest.mark.fast

_RK = fts.RIDER_KEY
_MORE = "If it hasn't reported yet, sell {k} more {sw} before the report: the pre-report trim is 50%."


# ── builders ─────────────────────────────────────────────────────────────────────────────

def _maybe_card(shares=100, score=40.0, ctx=None, bundle=None, now=ST.NOW, today=ST.TUE):
    dec, card = ST._card(ST._row(score, shares=shares),
                         bundle if bundle is not None else ST._bundle(ST._iso(0, today)),
                         ctx, now, today)
    assert card is not None and dec["maybe"], dec
    return card


def _payload(d, *, fixed_pct=False, rider=None, tail=None):
    return {"trim_shares": d, "trim_dollars": d * 100.0, "from_weight": 14.0,
            "target_weight": 8.0, "reason_key": "lock" if fixed_pct else "weak_large",
            "directive_tail": tail if tail is not None else f" At minimum, trim ({d} shares).",
            "why_tail": "", "fixed_pct": fixed_pct, "rider": rider}


def _more_key(card):
    v = card.get(sst.REPORT_TRIM_KEY)
    return v["shares"] if isinstance(v, dict) else None


def _clause_count(card):
    return card["directive"].count("If it hasn't reported yet")


def _grow_via_fold(card, review_items, extra=None):
    """Settle `review_items` (tagged Review trims) / `extra` (the floor) into `card`
    exactly as `daily_briefing` does: fold, then apply the payload. Returns the payload."""
    _, payloads = fold_mod.fold(review_items, [card], extra_candidates=extra)
    assert set(payloads) == {"AAA"}, payloads
    assert fold_mod.apply_payload(fold_mod.act_item_for([card], "AAA"), payloads["AAA"])
    return payloads["AAA"]


# ── the pinned example (spec 2.11) ───────────────────────────────────────────────────────

def test_bf_a_lock_grows_a_25_percent_sell_card_and_the_clause_says_the_rest_to_50_percent():
    card = _maybe_card(shares=100)                       # n = 25, k = 25: the 50% pre-report trim = 50
    assert card["trim_shares"] == 25 and _more_key(card) == 25
    payload = _grow_via_fold(card, [AT._stop(True, shares=40)])
    assert payload["reason_key"] == "lock" and payload["trim_shares"] == 40
    assert card["min_trim"]["trim_shares"] == 40
    # 50 - 40 = 10 more, never the stale 25 (an over-sell of 15 shares on a report day)
    assert _MORE.format(k=10, sw="shares") in card["directive"]
    assert "sell 25 more" not in card["directive"]
    assert _more_key(card) == 10
    assert card[sst.REPORT_TRIM_KEY]["deadline"] == "before the report"
    assert _clause_count(card) == 1


def test_bf_b_the_stale_clause_never_survives_in_reason_or_directive():
    card = _maybe_card(shares=100)
    _grow_via_fold(card, [AT._weak(40)])
    assert "sell 25 more" not in card["directive"] and "sell 25 more" not in card["reason"]
    assert card["reason"].startswith(card["directive"])


# ── property: n_sold_now + more <= max(D, n50) ───────────────────────────────────────────

@pytest.mark.parametrize("shares", [10, 17, 40, 63, 100, 137, 250, 401])
def test_bf_c_property_total_sold_never_exceeds_the_larger_of_the_grown_size_and_the_50_pct_trim(shares):
    base = _maybe_card(shares=shares)
    n, k = base["trim_shares"], base[sst.REPORT_TRIM_KEY]["shares"]
    n50 = n + k
    assert n50 == int(shares * EARNINGS_WEAK_TRIM_PCT / 100.0)
    seen_zero = seen_one = seen_below = seen_above = False
    for d in range(n + 1, n50 + 5):                      # D < n50, = n50 - 1, = n50, > n50
        card = copy.deepcopy(base)
        assert fold_mod.apply_payload(card, _payload(d))
        more = _more_key(card) or 0
        assert d + more <= max(d, n50), (shares, d, more)
        assert d + more >= min(d, n50) or more == 0     # and never an under-sell of the target
        assert d + more == max(d, n50)                  # exactly one target: no over, no under
        if more:
            assert _MORE.format(k=more, sw=share_word(more)) in card["directive"]
            assert _clause_count(card) == 1
        else:
            assert "hasn't reported yet" not in card["directive"]
            assert sst.REPORT_TRIM_KEY not in card      # the key is dropped with the clause
        seen_zero |= (n50 - d == 0)
        seen_one |= (n50 - d == 1)
        seen_below |= (d < n50)
        seen_above |= (d > n50)
    assert seen_zero and seen_below and seen_above
    assert seen_one or n50 - n <= 1


def test_bf_d_d_below_equal_and_above_the_50_pct_trim_are_each_pinned():
    n50 = 50                                              # 100 shares
    for d, want in ((30, 20), (49, 1), (50, None), (51, None), (80, None)):
        card = _maybe_card(shares=100)
        assert fold_mod.apply_payload(card, _payload(d))
        assert _more_key(card) == want, d
        assert ("hasn't reported yet" in card["directive"]) is (want is not None)
    assert n50 == int(100 * EARNINGS_WEAK_TRIM_PCT / 100.0)


# ── the exit leg is unchanged ────────────────────────────────────────────────────────────

def test_bf_e_the_exit_leg_is_unchanged_when_the_card_grows():
    dec, card = ST._card(ST._row(25.0, shares=75), ST._bundle(ST._iso(0)))   # Strong Sell, MAYBE
    assert dec["maybe"] and card[sst.REPORT_EXIT_KEY]["shares"] == 75
    old_dir = card["directive"]
    clause = old_dir[old_dir.index(" If it hasn't reported yet"):]
    assert "sell all 75 shares" in clause
    key_before = dict(card[sst.REPORT_EXIT_KEY])
    assert fold_mod.apply_payload(card, _payload(30))
    assert card["directive"].endswith(clause)             # the same sentence, the same place
    assert card[sst.REPORT_EXIT_KEY] == key_before and sst.REPORT_TRIM_KEY not in card


# ── fold_conditional then apply_payload (adversarial (b)) ────────────────────────────────

@pytest.mark.parametrize("d_grown, want", [(20, 5), (24, 1), (25, None), (30, None)])
def test_bf_f_fold_conditional_then_apply_payload_rebases_k_prime(d_grown, want):
    det, cond = ST._det_card(18), ST._cond_trim_card(25)  # d = 18, k = 25: the target is 25 shares
    out = sst.fold_conditional(det, cond)
    assert out[sst.REPORT_TRIM_KEY]["shares"] == 7
    assert out["fold_tail"]["cond"]["n"] == 18 and out["fold_tail"]["cond"]["shares"] == 7
    assert fold_mod.apply_payload(out, _payload(d_grown))
    assert _more_key(out) == want
    if want is None:
        assert "hasn't reported yet" not in out["directive"] and sst.REPORT_TRIM_KEY not in out
    else:
        assert _MORE.format(k=want, sw=share_word(want)) in out["directive"]
        assert _clause_count(out) == 1
    assert out["directive"].startswith("Trim into the weakness.")   # starts from the size-free text


def test_bf_g_a_sub_share_sell_leg_then_apply_payload():
    # 3 shares: the 25% trim is under one share (no definite trim), the 50% trim is 1 share
    s = ST._row(40.0, shares=3)
    dec, cond = ST._card(s, ST._bundle(ST._iso(0)))
    assert dec["mode"] == "subshare" and cond[sst.REPORT_TRIM_KEY]["shares"] == 1
    det = ST._det_card(None)                              # an unreadable d: the fold keeps k = 1
    out = sst.fold_conditional(det, cond)
    assert out[sst.REPORT_TRIM_KEY]["shares"] == 1 and out["fold_tail"]["cond"]["n"] == 0
    assert fold_mod.apply_payload(out, _payload(2))       # a larger trim sells 2: 0 + 1 - 2 < 1
    assert sst.REPORT_TRIM_KEY not in out and "hasn't reported yet" not in out["directive"]
    # a sub-share leg with a readable d at or above the target never builds a clause at all
    out2 = sst.fold_conditional(ST._det_card(18), cond)
    assert sst.REPORT_TRIM_KEY not in out2 and "fold_tail" not in out2


# ── the REST card (a sale today) and the day-ahead MAYBE ─────────────────────────────────

def test_bf_h_the_rest_card_after_a_sale_today_is_rebased_on_the_50_pct_target():
    ctx = ST._ctx(ST._tr(("SELL", 10, ST._SALE_TODAY)))
    card = _maybe_card(shares=100, ctx=ctx, bundle=ST._bundle(ST._iso(0), peak=ST._ANCHOR))
    n, k = card["trim_shares"], card[sst.REPORT_TRIM_KEY]["shares"]
    assert (n, k) == (17, 28) and "already sold 10 shares" in card["directive"]
    assert fold_mod.apply_payload(card, _payload(30))
    assert _more_key(card) == n + k - 30 == 15
    assert _MORE.format(k=15, sw="shares") in card["directive"]
    assert "sell 28 more" not in card["directive"]


def test_bf_i_the_day_ahead_maybe_says_the_next_open_with_the_rebased_count():
    _, card = ST._card(ST._row(40.0, shares=100), ST._bundle(ST._iso(2, ST.SAT)), None,
                       ST.SAT_NOW, ST.SAT)
    assert card[sst.REPORT_TRIM_KEY]["shares"] == 25 and "Sell 25 more shares at Monday's open" in card["directive"]
    assert fold_mod.apply_payload(card, _payload(40))
    assert ("Sell 10 more shares at Monday's open, if it hasn't reported by then: the pre-report "
            "trim is 50%.") in card["directive"]
    assert "Sell 25 more" not in card["directive"] and _more_key(card) == 10
    card2 = ST._card(ST._row(40.0, shares=100), ST._bundle(ST._iso(2, ST.SAT)), None,
                     ST.SAT_NOW, ST.SAT)[1]
    assert fold_mod.apply_payload(card2, _payload(50))    # D = the target: dropped
    assert "Monday's open" not in card2["directive"] and sst.REPORT_TRIM_KEY not in card2


# ── the unread rider: from the winner, last, once ────────────────────────────────────────

def _unread_card(shares=100):
    return _maybe_card(shares=shares, ctx=ST._ctx(None, unread=True))


def test_bf_j_the_sell_card_alone_carries_its_rider_last_and_once():
    card = _unread_card()
    rider = card[_RK]
    assert card["directive"].endswith(rider) and card["directive"].count(rider) == 1


def test_bf_k_a_fixed_percent_winner_with_its_own_rider_puts_it_last_once_after_the_clause():
    card = _unread_card()
    lock_rider = "If you already sold AAA today, skip this trim: today's trim is done (lock)."
    lock = AT._stop(True, shares=40)
    lock[_RK] = lock_rider
    payload = _grow_via_fold(card, [lock])
    assert payload["fixed_pct"] is True and payload["rider"] == lock_rider
    d = card["directive"]
    assert d.endswith(lock_rider) and d.count(lock_rider) == 1
    assert d.index("If it hasn't reported yet") < d.index(lock_rider)         # rider LAST
    assert card[_RK] == lock_rider                                            # keep_riders sees it
    assert fts.keep_riders([card])[0] is card
    assert "skip this trim: today's trim is done (the trade journal" not in d  # the old one is gone


def test_bf_l_a_fixed_percent_winner_with_no_rider_keeps_the_cards_own_rider():
    card = _unread_card()
    rider = card[_RK]
    _grow_via_fold(card, [AT._stop(True, shares=40)])
    assert card["directive"].endswith(rider) and card["directive"].count(rider) == 1


def test_bf_m_the_floor_winner_rider_and_the_card_rider_appear_once():
    card = _unread_card()
    rider = card[_RK]
    floor = AT._floor(40)
    floor[_RK] = rider
    payload = _grow_via_fold(card, [], extra={"AAA": [floor]})
    assert payload["reason_key"] == "deterioration_floor" and payload["fixed_pct"] is True
    assert card["directive"].count(rider) == 1 and card["directive"].endswith(rider)


@pytest.mark.parametrize("review", [AT._weak, AT._earn])
def test_bf_n_a_holdings_netted_winner_gets_no_rider_and_keep_riders_does_not_restore_it(review):
    card = _unread_card()
    rider = card[_RK]
    payload = _grow_via_fold(card, [review(40)])
    assert payload["fixed_pct"] is False
    assert rider not in card["directive"] and rider not in card["reason"]
    assert _RK not in card
    assert fts.keep_riders([card])[0] is card
    assert _MORE.format(k=10, sw="shares") in card["directive"]               # the clause stays, re-based


def test_bf_o_a_concentration_winner_gets_no_rider_either():
    card = _unread_card()
    conc = AT._weak(40)
    conc["action"] = dict(conc["action"], reason_key="concentration")
    conc["_u6_kind"] = "concentration"
    payload = _grow_via_fold(card, [conc])
    assert payload["reason_key"] == "concentration" and payload["fixed_pct"] is False
    assert _RK not in card and "skip this trim" not in card["directive"]


def test_bf_p_a_deterioration_card_with_its_rider_and_a_folded_leg_keeps_rider_last_once():
    det = ST._det_card(18)
    rider = fts.unread_rider("AAA")
    det[_RK] = rider
    det["directive"] += f" {rider}"
    out = sst.fold_conditional(det, ST._cond_trim_card(25))
    assert fold_mod.apply_payload(out, _payload(22, fixed_pct=True))
    d = out["directive"]
    assert d.endswith(rider) and d.count(rider) == 1 and d.index("hasn't reported") < d.index(rider)
    assert _more_key(out) == 3
    out2 = sst.fold_conditional(det, ST._cond_trim_card(25))
    assert fold_mod.apply_payload(out2, _payload(22))        # holdings-netted: no rider, no key
    assert rider not in out2["directive"] and _RK not in out2


def test_bf_q_a_payload_without_fixed_pct_leaves_the_riders_as_built():
    card = _unread_card()
    rider = card[_RK]
    p = _payload(40)
    del p["fixed_pct"], p["rider"]
    assert fold_mod.apply_payload(card, p)
    assert card["directive"].endswith(rider) and card[_RK] == rider


# ── the unconfirmed-date clause is kept, once ────────────────────────────────────────────

def test_bf_r_the_unconfirmed_date_sentence_survives_growth_once():
    dec, card = ST._card(ST._row(40.0, shares=100), ST._bundle(None, state="failed"))
    su = card["fold_tail"]["su_clause"].strip()
    assert su and card["fold_tail"]["cond"] is None
    assert fold_mod.apply_payload(card, _payload(40))
    assert card["directive"].count(su) == 1 and card["directive"].endswith(su)
    assert sst.REPORT_TRIM_KEY not in card


# ── time matrix ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("hh, mm", [(8, 0), (10, 0), (15, 55)])
def test_bf_s_report_day_before_open_and_in_session_rebases(hh, mm):
    card = _maybe_card(shares=100, now=ST._et(2026, 12, 15, hh, mm))
    assert fold_mod.apply_payload(card, _payload(40))
    assert _more_key(card) == 10 and _clause_count(card) == 1


def test_bf_t_report_day_after_the_close_has_no_clause_to_rebase():
    now = ST._et(2026, 12, 15, 16, 30)
    dec, card = ST._card(ST._row(40.0, shares=100), ST._bundle(ST._iso(0)), None, now)
    assert not dec["maybe"] and card["fold_tail"]["cond"] is None
    before = card["directive"]
    assert fold_mod.apply_payload(card, _payload(40))
    assert "hasn't reported yet" not in card["directive"] and sst.REPORT_TRIM_KEY not in card
    assert before.startswith("Trim 25 of 100 shares of AAA")


@pytest.mark.parametrize("day", [date(2026, 3, 9), date(2026, 11, 2)])   # the Monday after each DST change
def test_bf_u_a_report_day_after_a_dst_change_rebases(day):
    now = ST._et(day.year, day.month, day.day, 10, 30)
    card = _maybe_card(shares=100, now=now, today=day, bundle=ST._bundle(ST._iso(0, day)))
    assert fold_mod.apply_payload(card, _payload(40))
    assert _more_key(card) == 10


# ── a card that does NOT grow is byte-identical ──────────────────────────────────────────

def test_bf_v_a_card_that_does_not_grow_is_untouched_by_the_fold():
    card = _maybe_card(shares=100)
    before = copy.deepcopy(card)
    # the largest candidate (a lock of 25) does not exceed the card's own 25: no payload
    _, payloads = fold_mod.fold([AT._stop(True, shares=25)], [card])
    assert payloads == {}
    assert card == before


def test_bf_w_the_unfolded_directive_is_the_old_directive_plus_clause_plus_rider():
    # strings pinned from HEAD (before B-F): `directive` is unchanged on every shape
    _, c1 = ST._card(ST._row(40.0, shares=100), ST._bundle(ST._iso(0)))
    assert c1["directive"] == ("Trim 25 of 100 shares of AAA: its composite score is in the Sell "
                               "zone. If it hasn't reported yet, sell 25 more shares before the "
                               "report: the pre-report trim is 50%.")
    assert c1["directive_folded"] == "Trim AAA: its composite score is in the Sell zone."
    c2 = _unread_card()
    assert c2["directive"] == (c1["directive"] + " " + c2[_RK])
    _, c3 = ST._card(ST._row(40.0, shares=100), ST._bundle(None, state="failed"))
    assert c3["directive"] == ("Trim 25 of 100 shares of AAA: its composite score is in the Sell "
                               "zone. AAA's next earnings date couldn't be read, so no pre-report "
                               "sale is decided; this trim is today's call.")


def test_bf_x_a_grown_card_with_no_leg_and_no_rider_reads_as_before():
    _, card = ST._card(ST._row(40.0, shares=100), ST._bundle(ST._iso(9)))    # out of the window
    assert card["fold_tail"] == {"cond": None, "su_clause": None, "rider": None,
                                 "trigger_swap": None}
    tail = " At minimum, trim 12.0% → ≈8.0% (40 shares)."
    assert fold_mod.apply_payload(card, _payload(40, tail=tail))
    assert card["directive"] == "Trim AAA: its composite score is in the Sell zone." + tail


def test_bf_y_a_legacy_sell_card_without_fold_tail_keeps_the_old_text_path():
    card = {"kind": "sell_signal", "ticker": "AAA", "directive": "D.", "why": "W.", "reason": "D. W.",
            "trim_shares": 25,
            "directive_folded": "Trim AAA. If it hasn't reported yet, sell 25 more shares before "
                                "the report: the pre-report trim is 50%."}
    assert fold_mod.apply_payload(card, _payload(40, tail=" At minimum, trim 40."))
    assert card["directive"] == card["directive_folded"] + " At minimum, trim 40."


# ── structured carrier + sibling readers ─────────────────────────────────────────────────

def test_bf_z_fold_tail_carries_the_original_n_and_the_leg():
    card = _maybe_card(shares=100)
    assert card["fold_tail"]["cond"] == {"kind": "trim", "shares": 25, "deadline": "before the report",
                                         "ahead": False, "by": card["fold_tail"]["cond"]["by"],
                                         "more": True, "n": 25}
    assert card["fold_tail"]["su_clause"] is None and card["fold_tail"]["rider"] is None
    sw = card["fold_tail"]["trigger_swap"]
    assert sw["maybe"] == card["trigger"] and sw["plain"].startswith("Sell before close. The rest stays")
    assert STOP_PROFIT_LOCK_TRIM_PCT > 0


def test_bf_zz_the_report_key_consumers_read_presence_only():
    # daily_briefing reads `REPORT_TRIM_KEY in a` (never the count): a dropped leg means the card
    # no longer owns the report-day call, as a leg `fold_conditional` dropped never did.
    import inspect
    import stock_analyzer.daily_briefing as db
    src = inspect.getsource(db)
    assert src.count("sell_signal_trim.REPORT_TRIM_KEY in a") == 2
    assert "REPORT_TRIM_KEY]" not in src and 'REPORT_TRIM_KEY)["shares"]' not in src


# ── fix round F1: the leg-scoped rider for a holdings-netted winner ──────────────────────

_LEG = ("If you already sold AAA {when}, take those shares off the {m} more {sw} (sell none of "
        "them if you already sold {m} or more): the trade journal couldn't be read to check.")


def test_bf_f1_a_holdings_netted_winner_with_a_surviving_leg_on_an_unread_journal_gets_the_leg_rider():
    card = _unread_card()                                   # n = 25, k = 25 (target 50)
    whole = card[_RK]
    _grow_via_fold(card, [AT._weak(40)])                     # D = 40: 10 more survives
    d = card["directive"]
    leg = _LEG.format(when="today", m=10, sw="shares")
    assert d.endswith(leg) and d.count(leg) == 1             # LAST, once
    assert d.index("If it hasn't reported yet") < d.index(leg)
    assert whole not in d and _RK not in card               # the whole-card rider stays gone
    assert fts.keep_riders([card])[0] is card


def test_bf_f1_the_leg_rider_uses_the_riders_own_window_word_and_the_plural_helper():
    card = _unread_card(shares=100)
    since = ("If you already sold AAA since its Tue Dec 8 peak, count those shares toward this 25% "
             "trim and sell only the rest (the trade journal couldn't be read to check).")
    card[_RK] = since
    card["fold_tail"]["rider"] = since
    assert fold_mod.apply_payload(card, _payload(49))        # 50 - 49 = 1 more
    assert card["directive"].endswith(_LEG.format(when="since its Tue Dec 8 peak", m=1, sw="share"))


@pytest.mark.parametrize("when", ["today", "since the last session"])
def test_bf_f1_the_real_unread_rider_builder_still_turns_the_leg_rider_on(when):
    # F1 reads the ticker and window from the card's rider TEXT: a wording change in
    # risk_off_session.unread_rider would silently turn it off (reviewer, B-F confirming round)
    from stock_analyzer import risk_off_session as ros
    assert when in (ros.TODAY, ros.SINCE_LAST_SESSION)
    card = _unread_card(shares=100)
    real = ros.unread_rider("AAA", when)
    card[_RK] = real
    card["fold_tail"]["rider"] = real
    assert fold_mod.apply_payload(card, _payload(40))        # 50 - 40 = 10 more
    assert card["directive"].endswith(_LEG.format(when=when, m=10, sw="shares"))


@pytest.mark.parametrize("d", [50, 51, 80])
def test_bf_f1_no_leg_rider_when_the_leg_is_dropped(d):
    card = _unread_card()
    assert fold_mod.apply_payload(card, _payload(d))
    assert "take those shares off" not in card["directive"] and _RK not in card


def test_bf_f1_no_leg_rider_for_an_exit_leg_a_fixed_percent_winner_or_a_readable_journal():
    dec, ex = ST._card(ST._row(25.0, shares=75), ST._bundle(ST._iso(0)), ST._ctx(None, unread=True))
    assert fold_mod.apply_payload(ex, _payload(30))
    assert "take those shares off" not in ex["directive"]
    fixed = _unread_card()
    assert fold_mod.apply_payload(fixed, _payload(40, fixed_pct=True))
    assert "take those shares off" not in fixed["directive"]
    readable = _maybe_card(shares=100)
    assert fold_mod.apply_payload(readable, _payload(40))
    assert "take those shares off" not in readable["directive"]
    assert _more_key(readable) == 10                          # the readable card needs no rider


def test_bf_f1_a_split_rider_is_not_an_unread_rider_and_gets_no_leg_rider():
    card = _maybe_card(shares=100)
    split = "Sales of AAA before its 2-for-1 split aren't counted (they are in the journal)."
    card[_RK] = split
    card["fold_tail"]["rider"] = split
    assert fold_mod.apply_payload(card, _payload(40))
    assert "take those shares off" not in card["directive"] and _RK not in card


@pytest.mark.parametrize("held_before", [100, 125, 160, 201])
def test_bf_f1_invariant_an_earlier_unseen_sale_never_pushes_the_total_past_the_target(held_before):
    import math
    h_all = held_before
    n50_all = math.floor(h_all * EARNINGS_WEAK_TRIM_PCT / 100.0)
    for s in (0, 1, 5, 12, 25, 40):                           # sold earlier today, unknown to the card
        h = h_all - s
        if h < 10:
            continue
        base = _unread_card(shares=h)                         # the card is built on what is left
        n, k = base["trim_shares"], base[sst.REPORT_TRIM_KEY]["shares"]
        n50 = n + k
        for dd in range(n + 1, n50 + 3):
            card = copy.deepcopy(base)
            assert fold_mod.apply_payload(card, _payload(dd))
            m = _more_key(card) or 0
            leg_sold = max(0, m - s) if m else 0              # the rider: take s off the M more
            assert s + dd + leg_sold <= max(s + dd, n50_all), (h_all, s, dd, m)
            if m:
                assert _LEG.format(when="today", m=m, sw=share_word(m)) in card["directive"]


# ── fix round F4: the trigger beside a dropped leg ───────────────────────────────────────

def test_bf_f4_a_dropped_leg_takes_the_plain_trigger():
    card = _maybe_card(shares=100)
    assert "If it has already reported, the rest stays under its held stop" in card["trigger"]
    assert fold_mod.apply_payload(card, _payload(50))        # D = target: the leg is dropped
    assert card["trigger"] == ("Sell before close. The rest stays under its held stop: a close "
                               "below it is a full exit at the next open.")


def test_bf_f4_a_surviving_leg_keeps_the_maybe_trigger_and_a_stop_watch_tail_survives_a_drop():
    card = _maybe_card(shares=100)
    before = card["trigger"]
    assert fold_mod.apply_payload(card, _payload(40))
    assert card["trigger"] == before
    card2 = _maybe_card(shares=100)
    card2["trigger"] += " Watch the close."
    assert fold_mod.apply_payload(card2, _payload(50))
    assert card2["trigger"].endswith(" Watch the close.") and "already reported" not in card2["trigger"]


def test_bf_f4_a_card_with_no_stop_trigger_variant_has_no_swap():
    dec, card = ST._card(ST._row(40.0, shares=100), ST._bundle(ST._iso(0)), None, ST.NOW, ST.TUE,
                         cond_stop=True)
    assert card["fold_tail"]["trigger_swap"] is None
    before = card["trigger"]
    assert fold_mod.apply_payload(card, _payload(50))
    assert card["trigger"] == before


# ── fix round F6: the n validation ───────────────────────────────────────────────────────

def test_bf_f6_n_reads_like_every_share_count_numpy_int_and_a_whole_float():
    import numpy as np
    for n in (np.int64(25), 25.0):
        card = _maybe_card(shares=100)
        card["fold_tail"]["cond"]["n"] = n
        assert fold_mod.apply_payload(card, _payload(40))
        assert _more_key(card) == 10, n


@pytest.mark.parametrize("bad", ["25", True, 2.5, None, float("nan")])
def test_bf_f6_an_unreadable_n_leaves_the_leg_as_built_never_a_silent_zero(bad):
    card = _maybe_card(shares=100)
    card["fold_tail"]["cond"]["n"] = bad
    assert fold_mod.apply_payload(card, _payload(40))
    assert _more_key(card) == 25 and _MORE.format(k=25, sw="shares") in card["directive"]


# ── fix round F2: the floor's rider through the real Brief build ─────────────────────────

def test_bf_f2_the_folded_floor_puts_its_own_since_rider_on_the_act_card_once_and_last():
    from unittest.mock import patch
    import stock_analyzer.daily_briefing as db
    import tests.test_fixed_trim_pace_wiring as W
    row = {"ticker": "AAA", "weight": 5.0, "price": 100.0, "stop": 98.0, "gap_to_stop": 2.0,
           "shares": 40, "pnl_pct": 30.0, "signal": "Sell", "score": 25.0}
    with patch("stock_analyzer.daily_briefing.deterioration_signals", return_value=[W._det(80.0)]):
        res = db.build_daily_briefing(
            port_df=W.make_port_df([row]), alert_list=[], risk_recs=[], news_items=[],
            macro_events=[], held_data={"AAA": {}}, scanner_results=None,
            portfolio_value=100_000.0, today=W._MON, market_context={"tone": "bull"},
            now_et=W._MON_NIGHT, trades_df=None, trades_unread=True)
    act = next(i for i in res["act_today"] if i.get("kind") == "sell_signal")
    assert act["min_trim"]["reason_key"] == "deterioration_floor" and act["min_trim"]["trim_shares"] == 20
    since = ("If you already sold AAA since its Tue Dec 15 peak, count those shares toward this 25% "
             "trim and sell only the rest (the trade journal couldn't be read to check).")
    assert act["directive"].count(since) == 1 and act["directive"].endswith(since)
    assert act[_RK] == since and "skip this trim" not in act["directive"]

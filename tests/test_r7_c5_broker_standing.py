"""R7 C5 (BrokerLineStandingSurfaces): the dated "Robinhood showed ..." line on the standing
surfaces that print a sell / trim size from the journal's shares, and the words under a
"📒 Log this trim" button.

Spec: docs/plans/r7-failed-reads.md "Wave 3" C5. The pure functions
`broker_qty_check.standing_line` / `prefill_note` are the REAL code in every test; the app.py
wiring is checked from source (no test imports app.py), as in tests/test_broker_qty_review_line.py.
"""
import re
from pathlib import Path

import pytest

from stock_analyzer import broker_qty_check as bq

ROOT = Path(__file__).resolve().parent.parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")

WHEN = "at Fri Nov 27, 4:15 PM ET"
CAPTURED = "2026-11-27T21:15:00Z"   # Fri Nov 27, 4:15 PM ET (EST)
MASK = lambda n: "••••"            # noqa: E731  (the Hide-values masker's shape)


def _entry(case, rh, book, stale=False, captured_at=CAPTURED):
    return {"case": case, "rh": rh, "book": book, "captured_at": captured_at, "stale": stale}


def _map(**kw):
    return {t.upper(): e for t, e in kw.items()}


# ── standing_line ────────────────────────────────────────────────────────────

def test_standing_line_sized_rh_less():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    assert bq.standing_line(m, "AAA", trim_shares=3) == (
        f"This size is from your journal's 6 shares; Robinhood showed 2 shares {WHEN}. "
        "Fix the journal (💰 Account → Broker Sync) and the size follows.")


def test_standing_line_sized_rh_more():
    m = _map(aaa=_entry(bq.CASE_RH_MORE, 9.0, 6.0))
    assert bq.standing_line(m, "AAA", trim_shares=1) == (
        f"This size is from your journal's 6 shares; Robinhood showed 9 shares {WHEN}. "
        "Fix the journal (💰 Account → Broker Sync) and the size follows.")


def test_standing_line_sized_rh_none():
    m = _map(aaa=_entry(bq.CASE_RH_NONE, 0.0, 6.0))
    assert bq.standing_line(m, "AAA", trim_shares=2) == (
        f"This size is from your journal's 6 shares; Robinhood showed no shares {WHEN}. "
        "Fix the journal (💰 Account → Broker Sync) and the size follows.")


@pytest.mark.parametrize("case,rh", [(bq.CASE_RH_LESS, 2.0), (bq.CASE_RH_MORE, 9.0),
                                     (bq.CASE_RH_NONE, 0.0)])
@pytest.mark.parametrize("size", [None, 0, 0.5, float("nan"), "x", True])
def test_standing_line_unsized_takes_the_neutral_card_form(case, rh, size):
    m = _map(aaa=_entry(case, rh, 6.0))
    got = bq.standing_line(m, "AAA", trim_shares=size)
    rh_words = "no shares" if case == bq.CASE_RH_NONE else f"{int(rh)} shares"
    assert got == f"Robinhood showed {rh_words}, your journal 6 ({WHEN})."
    assert "This size is from" not in got


def test_standing_line_no_size_argument_is_unsized():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    assert bq.standing_line(m, "AAA") == bq.standing_line(m, "AAA", trim_shares=None)
    assert "This size is from" not in bq.standing_line(m, "AAA")


def test_standing_line_dollar_sized_is_the_neutral_review_form_even_with_a_size():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0), bbb=_entry(bq.CASE_RH_NONE, 0.0, 4.0))
    assert bq.standing_line(m, "AAA", trim_shares=5, dollar_sized=True) == (
        f"Robinhood showed 2 shares of AAA, your journal 6 ({WHEN}).")
    assert bq.standing_line(m, "BBB", trim_shares=5, dollar_sized=True) == (
        f"Robinhood showed no shares of BBB, your journal 4 ({WHEN}).")


def test_standing_line_stale_entry_is_marked_not_rechecked():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0, stale=True))
    assert "(not re-checked since)" in bq.standing_line(m, "AAA", trim_shares=3)
    assert "(not re-checked since)" in bq.standing_line(m, "AAA", dollar_sized=True)


def test_standing_line_robinhood_only_is_none():
    m = _map(aaa=_entry(bq.CASE_RH_ONLY, 3.0, 0.0))
    assert bq.standing_line(m, "AAA", trim_shares=2) is None
    assert bq.standing_line(m, "AAA", dollar_sized=True) is None


@pytest.mark.parametrize("tmap", [None, {}, [], "x", 0])
def test_standing_line_not_checked_or_clean_map_is_none(tmap):
    # None = not checked, {} = checked and nothing differs: neither prints a line, and
    # nothing here ever words an all-clear.
    assert bq.standing_line(tmap, "AAA", trim_shares=2) is None
    assert bq.standing_line(tmap, "AAA", dollar_sized=True) is None


def test_standing_line_unknown_or_blank_ticker_is_none():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    assert bq.standing_line(m, "ZZZ", trim_shares=2) is None
    assert bq.standing_line(m, "", trim_shares=2) is None
    assert bq.standing_line(m, None, trim_shares=2) is None


def test_standing_line_ticker_is_normalised():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    assert bq.standing_line(m, " aaa ", trim_shares=2) == bq.standing_line(m, "AAA", trim_shares=2)


@pytest.mark.parametrize("bad", [
    None, "x", 5, {}, {"case": "rh_less"}, {"case": "weird", "rh": 1, "book": 2},
    {"case": "rh_less", "rh": "a", "book": 2}, {"case": "rh_less", "rh": 1, "book": None},
    {"case": "rh_less", "rh": float("nan"), "book": 2},
])
def test_standing_line_malformed_entry_is_none(bad):
    assert bq.standing_line({"AAA": bad}, "AAA", trim_shares=2) is None
    assert bq.standing_line({"AAA": bad}, "AAA", dollar_sized=True) is None


def test_standing_line_masked_fmt_hides_counts_and_keeps_plural():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 1.0, 6.0))
    got = bq.standing_line(m, "AAA", trim_shares=2, fmt=MASK)
    assert got == (f"This size is from your journal's •••• shares; Robinhood showed •••• shares "
                   f"{WHEN}. Fix the journal (💰 Account → Broker Sync) and the size follows.")
    assert "1 share" not in got and "6" not in got
    neutral = bq.standing_line(m, "AAA", dollar_sized=True, fmt=MASK)
    assert neutral == f"Robinhood showed •••• shares of AAA, your journal •••• ({WHEN})."


def test_standing_line_unmasked_singular_is_share():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 1.0, 6.0))
    assert "Robinhood showed 1 share " in bq.standing_line(m, "AAA", trim_shares=2)


def test_standing_line_a_raising_fmt_never_raises():
    def boom(_n):
        raise RuntimeError("x")
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    assert bq.standing_line(m, "AAA", trim_shares=2, fmt=boom) == bq.standing_line(m, "AAA", trim_shares=2)


def test_standing_line_is_plain_text():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    for line in (bq.standing_line(m, "AAA", trim_shares=2),
                 bq.standing_line(m, "AAA", dollar_sized=True)):
        assert "$" not in line and "**" not in line and "<" not in line


def test_standing_line_matches_review_card_line_for_the_same_review_trim():
    # The standing line is the Review-trim-in-Act line: one wording across surfaces.
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    item = {"_source": "review", "ticker": "AAA",
            "action": {"type": "TRIM_TO_TARGET", "trim_shares": 3}}
    assert bq.standing_line(m, "AAA", trim_shares=3) == bq.review_card_line(item, m)
    pt = {"_source": "review", "ticker": None,
          "action": {"type": "PROTECTIVE_TRIM", "trim_ticker": "AAA", "trim_shares": 3}}
    assert bq.standing_line(m, "AAA", dollar_sized=True) == bq.review_card_line(pt, m)


# ── prefill_note ─────────────────────────────────────────────────────────────

def test_prefill_note_rh_none_exact():
    e = _entry(bq.CASE_RH_NONE, 0.0, 6.0)
    assert bq.prefill_note(e, "AAA", 2) == (
        f"Robinhood showed no AAA shares {WHEN}. If you already sold the whole position, "
        "log all 6 shares from your journal, not just this trim.")


def test_prefill_note_rh_less_exact():
    e = _entry(bq.CASE_RH_LESS, 2.0, 6.0)
    assert bq.prefill_note(e, "AAA", 3) == (
        f"Robinhood showed 2 shares {WHEN}, fewer than your journal's 6; "
        "log what you actually sold.")


def test_prefill_note_rh_less_one_share_is_singular():
    e = _entry(bq.CASE_RH_LESS, 1.0, 6.0)
    assert bq.prefill_note(e, "AAA", 3) == (
        f"Robinhood showed 1 share {WHEN}, fewer than your journal's 6; "
        "log what you actually sold.")


def test_prefill_note_one_share_journal_position_is_singular():
    e = _entry(bq.CASE_RH_NONE, 0.0, 1.0)
    assert "log all 1 share from your journal" in bq.prefill_note(e, "AAA", 1)


@pytest.mark.parametrize("case,rh,book", [(bq.CASE_RH_MORE, 9.0, 6.0), (bq.CASE_RH_ONLY, 3.0, 0.0)])
def test_prefill_note_rh_more_and_rh_only_are_none(case, rh, book):
    assert bq.prefill_note(_entry(case, rh, book), "AAA", 2) is None


@pytest.mark.parametrize("bad", [
    None, "x", 5, {}, {"case": "rh_less"}, {"case": "weird", "rh": 1, "book": 2},
    {"case": "rh_less", "rh": "a", "book": 2}, {"case": "rh_none", "rh": 0, "book": None},
    {"case": "rh_less", "rh": float("nan"), "book": 2},
])
def test_prefill_note_malformed_entry_is_none(bad):
    assert bq.prefill_note(bad, "AAA", 2) is None


def test_prefill_note_blank_ticker_is_none():
    e = _entry(bq.CASE_RH_NONE, 0.0, 6.0)
    assert bq.prefill_note(e, "", 2) is None
    assert bq.prefill_note(e, None, 2) is None


def test_prefill_note_stale_entry_carries_the_not_rechecked_note():
    for case, rh in ((bq.CASE_RH_NONE, 0.0), (bq.CASE_RH_LESS, 2.0)):
        got = bq.prefill_note(_entry(case, rh, 6.0, stale=True), "AAA", 2)
        assert "(not re-checked since)" in got


def test_prefill_note_missing_capture_time_says_last_check():
    e = _entry(bq.CASE_RH_LESS, 2.0, 6.0, captured_at=None)
    assert "at the last check" in bq.prefill_note(e, "AAA", 2)


def test_prefill_note_masks_counts_and_keeps_plural():
    got_none = bq.prefill_note(_entry(bq.CASE_RH_NONE, 0.0, 1.0), "AAA", 1, fmt=MASK)
    assert "log all •••• shares from your journal" in got_none
    got_less = bq.prefill_note(_entry(bq.CASE_RH_LESS, 1.0, 6.0), "AAA", 3, fmt=MASK)
    assert got_less == (f"Robinhood showed •••• shares {WHEN}, fewer than your journal's ••••; "
                        "log what you actually sold.")


def test_prefill_note_never_depends_on_the_trim_size_and_is_plain_text():
    e = _entry(bq.CASE_RH_NONE, 0.0, 6.0)
    assert bq.prefill_note(e, "AAA", 1) == bq.prefill_note(e, "AAA", 999) == bq.prefill_note(e, "AAA", None)
    got = bq.prefill_note(e, "AAA", 2)
    assert "$" not in got and "**" not in got and "<" not in got


def test_prefill_note_a_raising_fmt_never_raises():
    def boom(_n):
        raise RuntimeError("x")
    e = _entry(bq.CASE_RH_LESS, 2.0, 6.0)
    assert bq.prefill_note(e, "AAA", 2, fmt=boom) == bq.prefill_note(e, "AAA", 2)


def test_module_docstring_lists_the_new_functions():
    assert "standing_line" in bq.__doc__ and "prefill_note" in bq.__doc__


# ── app.py wiring (source checks: no test imports app.py) ────────────────────

MAP_READ = '_get_or_offline(st.session_state, "_broker_drift_cache")'


def _slice(start, end, src=APP):
    i = src.index(start)
    j = src.index(end, i + len(start))
    return src[i:j]


# (name, start marker, end marker, map variable the block passes to the function)
_STANDING_SITES = [
    # (📡 Signals left this list in A4 C3a-ii, like 🔗 Risk Analysis in A4 C3a-i: its single-name card states a decision and
    # carries no share size, so there is nothing to compare Robinhood's count with. The ⚖️ Rebalancer left in
    # A4 C3a-iii for the same reason: it sizes no sale.)
    ("catalyst_watch", "def _render_holdings_earnings(", '\nif page == "🏠 Home":', "_pb_bq_map"),
]


@pytest.mark.parametrize("name,start,end,var", _STANDING_SITES, ids=[s[0] for s in _STANDING_SITES])
def test_standing_page_block_wires_the_line_from_the_published_verdict(name, start, end, var):
    block = _slice(start, end)
    # the map comes from the Home-published verdict, read through get_or_offline, and only
    # while the verdict's epoch is still the current one (`standing_map`); never `ticker_map`
    assert re.search(
        re.escape(var) + r"\s*=\s*broker_qty_check\.standing_map\(\s*" + re.escape(MAP_READ)
        + r",\s*st\.session_state\.get\(\"_broker_drift_epoch\"\),\s*_coord_epoch\(\)\)",
        block), f"{name}: {var} not built from standing_map over {MAP_READ}"
    assert "broker_qty_check.ticker_map(" not in block, name
    # and the line is rendered from it through standing_line
    assert re.search(r"broker_qty_check\.standing_line\(\s*" + re.escape(var) + r"\b", block), name
    # a raising line never drops the card
    assert "a raising line must never drop" in block


def test_signals_carries_no_broker_line_since_the_card_sizes_no_sale():
    # A4 C3a-ii: a Signals trim / review card relays Act Today's decision and sizes no sale (the
    # old Log-trade button and its prefill note are gone), so there is no journal count to compare
    # Robinhood's with. The page reads no broker verdict at all.
    block = _slice('elif page == "📡 Signals & Advice":', 'elif page == "🔗 Risk Analysis":')
    assert "broker_qty_check" not in block
    assert "_sa_bq_map" not in block


def test_rebalancer_carries_no_broker_line_since_the_rows_size_no_sale():
    # A4 C3a-iii: an overweight row relays Act Today's decision and sizes no sale, so there is
    # no journal count to compare Robinhood's with.
    block = _slice("### ⚖️ Rebalancing Advisor", "# ── Sentiment Velocity")
    assert "broker_qty_check" not in block
    assert "_rb_bq_map" not in block


def test_home_tuneup_cards_wire_the_line_with_the_act_card_formatter():
    block = _slice("🔧 Portfolio Tune-up ({len(_db_tuneup)})", "# TuneupNoteOrphaned")
    assert re.search(r"broker_qty_check\.standing_line\(\s*_bq_map,\s*_tu\.get\(\"subject\"\)", block)
    assert "trim_shares=_tu.get(\"trim_shares\")" in block
    assert "card_type=_tu.get(\"type\")" in block
    assert "fmt=_bq_fmt" in block


def test_home_bq_map_is_read_from_the_published_verdict():
    assert re.search(
        r"_bq_map\s*=\s*broker_qty_check\.ticker_map\(\s*" + re.escape(MAP_READ) + r"\)", APP)


def test_home_log_this_trim_buttons_carry_the_prefill_note():
    # key_suffix="mintrim" (a folded min_trim on an Act card) and trimlog_{idx} (a Review trim)
    mint = _slice('key_suffix="mintrim"', "# Combined elevated card")
    assert "broker_qty_check.prefill_note(" in mint and "fmt=_bq_fmt" in mint
    assert "broker_qty_check.entry_for(_bq_map, _db_ticker)" in mint
    trim = _slice('key_suffix=f"trimlog_{_card_idx}"', '# "Mark Done" form for stop-raise actions')
    assert "broker_qty_check.prefill_note(" in trim and "fmt=_bq_fmt" in trim
    assert "broker_qty_check.entry_for(_bq_map, _trim_tkr)" in trim


def test_prefill_note_never_touches_the_prefilled_number():
    # The note is a caption AFTER the button: the button's shares= argument is unchanged.
    for marker, shares_arg in (('key_suffix="mintrim"', "shares=float(_db_mt_sh)"),
                               ('key_suffix=f"trimlog_{_card_idx}"', "shares=_trim_sh_f")):
        i = APP.index(marker)
        before = APP[max(0, i - 700):i]
        assert shares_arg in before
        after = APP[i:i + 1400]
        assert "prefill_note(" in after and "st.caption(" in after


def test_no_standing_site_words_an_all_clear_from_a_missing_map():
    # Every new site renders a line only `if <line>:`; none has an else/elif that prints
    # a "matches" sentence.
    assert "Robinhood matches" not in APP
    assert "matches your journal" not in APP


# ── review fixes: beta is dollar-sized, the verdict must be current, once per subject ─────

def test_standing_line_beta_card_type_takes_the_neutral_form_whatever_the_size():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    neutral = f"Robinhood showed 2 shares of AAA, your journal 6 ({WHEN})."
    for size in (None, 0, 3, 50):
        assert bq.standing_line(m, "AAA", trim_shares=size, card_type="beta") == neutral
    # the false-cause sentence never appears for a beta card
    assert "This size is from" not in bq.standing_line(m, "AAA", trim_shares=3, card_type="beta")


def test_standing_line_single_name_card_type_keeps_the_sized_form():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    got = bq.standing_line(m, "AAA", trim_shares=3, card_type="single_name_concentration")
    assert got.startswith("This size is from your journal's 6 shares;")
    assert got == bq.standing_line(m, "AAA", trim_shares=3)
    assert bq.standing_line(m, "AAA", trim_shares=3, card_type=None) == got


def test_beta_card_type_matches_the_strings_the_cards_carry():
    # the Home Tune-up card (`_portfolio_tuneup`) and the Risk Analysis rec both use "beta"
    assert bq._DOLLAR_SIZED_STANDING_TYPES == frozenset({"beta"})
    src_ra = (ROOT / "stock_analyzer" / "risk_advisor.py").read_text(encoding="utf-8")
    src_db = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert '"type":     "beta"' in src_ra and 'if rtype == "beta":' in src_db


def test_beta_neutral_line_is_the_protective_trim_wording():
    m = _map(aaa=_entry(bq.CASE_RH_NONE, 0.0, 6.0))
    assert (bq.standing_line(m, "AAA", trim_shares=4, card_type="beta")
            == bq.standing_line(m, "AAA", dollar_sized=True))


def test_standing_line_explicit_has_size_overrides_the_derivation():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    sized = bq.standing_line(m, "AAA", has_size=True)
    assert sized.startswith("This size is from your journal's 6 shares;")
    assert bq.standing_line(m, "AAA", has_size=True) == bq.standing_line(m, "AAA", trim_shares=3)
    unsized = bq.standing_line(m, "AAA", trim_shares=9, has_size=False)
    assert "This size is from" not in unsized
    # a dollar-sized card stays neutral even with has_size=True
    assert "This size is from" not in bq.standing_line(m, "AAA", has_size=True, card_type="beta")


@pytest.mark.parametrize("v_epoch,epoch,expect_map", [
    (3, 3, True), (0, 0, True), (3, 4, False), (4, 3, False),
    (None, 3, False), (3, None, False), (None, None, False),
    (True, True, False), (1, True, False), (True, 1, False), ("3", 3, False), (3.0, 3, False),
])
def test_standing_map_epoch_boundary(v_epoch, epoch, expect_map):
    verdict = {"state": "none", "reason": "clean"}
    got = bq.standing_map(verdict, v_epoch, epoch)
    assert got == ({} if expect_map else None)


def test_standing_map_returns_the_ticker_map_when_current():
    verdict = {"state": "drift", "captured_at": CAPTURED, "is_stale": False,
               "diff": {"qty_mismatch": [{"ticker": "aaa", "rh_shares": 2, "app_shares": 6}]}}
    assert bq.standing_map(verdict, 5, 5) == bq.ticker_map(verdict)
    assert bq.standing_map(verdict, 5, 5)["AAA"]["case"] == bq.CASE_RH_LESS
    assert bq.standing_map(verdict, 5, 6) is None      # the journal moved since the verdict


@pytest.mark.parametrize("verdict", [None, "x", 3, {"state": "unknown"}, {"state": "drift"}])
def test_standing_map_not_checked_verdict_is_none_even_when_current(verdict):
    assert bq.standing_map(verdict, 2, 2) is None


def test_entry_for_normalises_like_the_map_keys():
    m = _map(aaa=_entry(bq.CASE_RH_LESS, 2.0, 6.0))
    assert bq.entry_for(m, " aaa ") is m["AAA"]
    for bad_map in (None, {}, [], "x"):
        assert bq.entry_for(bad_map, "AAA") is None
    assert bq.entry_for(m, "ZZZ") is None and bq.entry_for(m, "") is None and bq.entry_for(m, None) is None
    assert bq.entry_for({"AAA": "junk"}, "AAA") is None


def test_home_publish_sets_the_epoch_next_to_the_verdict():
    i = APP.index('st.session_state["_broker_drift_cache"] = _drift_verdict')
    nxt = APP[i:i + 600]
    assert 'st.session_state["_broker_drift_epoch"] = _coord_epoch()' in nxt


def test_no_standing_page_reads_the_verdict_through_ticker_map_directly():
    # Home (`_bq_map`, `_chip_bq_map`) republishes every run and keeps `ticker_map`; every other
    # read of the published verdict must go through `standing_map`.
    for m in re.finditer(r"broker_qty_check\.ticker_map\(", APP):
        line_start = APP.rfind("\n", 0, m.start()) + 1
        assigned = APP[line_start:m.start()].strip()
        assert assigned.startswith(("_bq_map", "_chip_bq_map")), assigned
    assert APP.count("broker_qty_check.standing_map(") == 1   # A4 C3a-ii: 📡 Signals left; C3a-iii: ⚖️ Rebalancer left


def test_risk_analysis_carries_no_broker_line_since_the_card_has_no_size():
    # A4 C3a-i: the single-name card states a decision and carries no share size; the beta card
    # never carried one (A4 C1). So the page reads no broker verdict at all.
    block = _slice('elif page == "🔗 Risk Analysis":', 'elif page == "🧩 Intelligence":')
    assert "broker_qty_check" not in block
    assert "_ra_bq_map" not in block and "_ra_bq_done" not in block


def test_catalyst_reduce_passes_has_size_and_exit_takes_the_full_exit_wording():
    block = _slice("def _render_holdings_earnings(", '\nif page == "🏠 Home":')
    # SellSignalEitherOr: an ACT_TODAY row (a relayed Sell card) shares the call with no size of its
    # own, so has_size is True only for a REDUCE
    assert re.search(
        r"standing_line\(\s*_pb_bq_map, _pb\[\"ticker\"\], has_size=\(_action == \"REDUCE\"\)\)", block)
    assert re.search(
        r"broker_qty_check\.card_line\(\s*broker_qty_check\.entry_for\(_pb_bq_map, _pb\[\"ticker\"\]\),"
        r"\s*_pb\[\"ticker\"\], \"deterioration_exit\", has_size=True\)", block)
    assert "trim_shares=_pb.get(\"shares\")" not in block


def test_catalyst_exit_kind_is_a_full_exit_kind_and_prints_the_whole_position_wording():
    assert "deterioration_exit" in bq.FULL_EXIT_KINDS
    m = _map(aaa=_entry(bq.CASE_RH_NONE, 0.0, 6.0))
    got = bq.card_line(bq.entry_for(m, "AAA"), "AAA", "deterioration_exit", has_size=True)
    assert got == (f"Robinhood showed no AAA shares {WHEN}. If you already sold, log the sale "
                   "in 📒 Trade Journal.")

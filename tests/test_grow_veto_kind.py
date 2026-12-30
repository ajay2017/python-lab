"""D1 C5 fix round (B1, spec c:/tmp/planner_1229/d1_c5_fix_spec.md): ONE kind table for a Grow Today veto
item, read by BOTH the morning email (`email_held_list.grow_held`) and the 📋 Watchlist page
(`watchlist_mirror`). The email's kind must equal the mirror's `view` for every veto list and every
per-item override, so the same name is never "not a buy" in one place and "no decision" in the other.
"""
import pytest

from stock_analyzer import email_held_list as H
from stock_analyzer import watchlist_lane as wl
from stock_analyzer import watchlist_mirror as wm

pytestmark = pytest.mark.fast


def _grow(**lists):
    g = {k: [] for k in wl._ALWAYS_KEYS}
    g.update(lists)
    return g


def _lane():
    return {"state": "ok", "cards": [], "withdrawn": [], "no_decision": [], "cooled": [],
            "lane_tickers": [], "banner": None}


def _email_kind(grow):
    (row,) = H.grow_held(["AAA"], wl.email_gate(grow), grow)
    return row["kind"], row["line"]


def _mirror(grow):
    g = dict(grow)
    g["watchlist_lane"] = _lane()
    r = wm.not_in_list(wm.digest(g), "AAA", None)
    return r["view"], r["line"]


@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_every_veto_key_is_the_same_kind_on_the_email_and_the_page(key):
    grow = _grow(**{key: [{"ticker": "AAA"}]})
    assert _email_kind(grow)[0] == _mirror(grow)[0], key


OVERRIDES = [
    ("group_held_picks", {"check": "group_unread"}),
    ("group_held_adds", {"check": "group_unmeasured"}),
    ("group_held_other", {"check": "group_unread"}),
    ("group_held_picks", {"check": "group"}),
    ("etf_screened_out", {"kind": "beta_unknown"}),
    ("etf_screened_out", {"kind": "beta"}),
    ("trend_held_picks", {"check": "trend_unread"}),
    ("trend_held_picks", {"check": "trend"}),
    ("news_skipped", {"label": "❌ Skip — Signals Disagree", "one_liner": "x"}),
    ("news_skipped", {"reason": "news is negative"}),
]


@pytest.mark.parametrize("key, extra", OVERRIDES)
def test_every_per_item_override_is_the_same_kind_on_the_email_and_the_page(key, extra):
    grow = _grow(**{key: [{"ticker": "AAA", **extra}]})
    assert _email_kind(grow)[0] == _mirror(grow)[0], (key, extra)


# ═════════════ the module itself ═════════════
from stock_analyzer import grow_veto_kind as GVK                      # noqa: E402
from stock_analyzer import watchlist_card_call as C                   # noqa: E402

# the 📋 page's table as it stood before the shared module (watchlist_mirror at HEAD): the page's table
# WINS, so every mirror line for a plain item must stay byte-identical to it
_OLD_PAGE_REASON = {
    "macro_blocked_picks": "a macro-event check holds it",
    "sector_blocked_picks": "its sector is over the cap",
    "sector_unknown_picks": "its sector couldn't be classified",
    "beta_blocked_picks": "the portfolio-beta check holds it",
    "beta_unknown_picks": "the portfolio-beta check couldn't run",
    "fit_unpriced_picks": "a holding in its sector couldn't be priced",
    "earnings_unknown_picks": "its next earnings date couldn't be confirmed",
    "earnings_waiting": "earnings are imminent, so it waits for the post-print setup",
    "news_skipped": "its news reads negative",
    "flat_day_held": "the flat-day check holds it",
    "price_held_picks": "its two price sources disagree",
    "deterioration_held_picks": "its own chart reads EXIT",
    "deterioration_unread_picks": "its own chart couldn't be read",
    "group_held_picks": "the correlated-group cap holds it",
    "group_held_adds": "the correlated-group cap holds it",
    "group_held_other": "the correlated-group cap holds it",
    "composite_skipped": "its composite doesn't pass Grow Today's check",
    "etf_screened_out": "the ETF screen holds it",
    "trend_held_picks": "the S&P 500 trend holds new entries",
}
_OLD_PAGE_GREY = {"sector_unknown_picks", "beta_unknown_picks", "fit_unpriced_picks",
                  "earnings_unknown_picks", "deterioration_unread_picks"}
# the one deliberate departure from the old page table (lead, fix round 2026-12-30): `composite_skipped` is a
# composite that loaded below the Buy line, a firm hold; the page called it grey "couldn't clear it"
_OLD_PAGE_REASON["composite_skipped"] = "its composite score is below the buy line"


def test_the_call_constants_equal_the_card_and_page_ones():
    assert GVK.NOT_TODAY == C.KIND_NOT_TODAY == wm.KIND_NOT_TODAY
    assert GVK.NO_DECISION == C.KIND_NO_DECISION == wm.KIND_NO_DECISION


def test_the_table_keys_equal_the_veto_keys_exactly_and_each_call_is_one_of_two():
    assert set(GVK.VETO_WORDS) == set(wl.VETO_KEYS)
    for key, (kind, phrase) in GVK.VETO_WORDS.items():
        assert kind in (GVK.NOT_TODAY, GVK.NO_DECISION) and phrase.strip() and not phrase.endswith("."), key
        assert GVK.classify(key) == (kind, phrase) == GVK.classify(key, {"ticker": "AAA"}), key


@pytest.mark.parametrize("key", wl.VETO_KEYS)
def test_a_plain_item_reads_byte_identical_on_the_page_to_before_the_shared_table(key):
    why = _OLD_PAGE_REASON[key]
    if key in _OLD_PAGE_GREY:
        want = {"line": f"No decision on a size: 🏠 Grow Today couldn't clear it ({why}).",
                "tone": "grey", "view": "no_decision"}
    else:
        want = {"line": f"Not a buy today: 🏠 Grow Today holds it ({why}).", "tone": "amber",
                "view": "not_today"}
    assert wm.veto_line(key) == want
    assert wm.veto_line(key, None) == want
    assert _mirror(_grow(**{key: [{"ticker": "AAA"}]})) == (want["view"], want["line"])


def test_an_unknown_list_is_a_firm_hold_as_the_page_always_said():
    assert wm.veto_line("no_such_list") == {
        "line": "Not a buy today: 🏠 Grow Today holds it (it is on one of its hold lists).",
        "tone": "amber", "view": "not_today"}


@pytest.mark.parametrize("key, extra, kind", [
    ("group_held_picks", {"check": "group_unread"}, "no_decision"),
    ("group_held_adds", {"check": "group_unmeasured"}, "no_decision"),
    ("group_held_other", {"check": "group_unread"}, "no_decision"),
    ("group_held_picks", {"check": "group"}, "not_today"),
    ("trend_held_picks", {"check": "trend_unread"}, "no_decision"),
    ("trend_held_picks", {"check": "trend"}, "not_today"),
    ("etf_screened_out", {"kind": "beta_unknown"}, "no_decision"),
    ("etf_screened_out", {"kind": "beta"}, "not_today"),
    ("etf_screened_out", {}, "not_today"),
])
def test_the_override_is_the_same_call_on_both_surfaces(key, extra, kind):
    grow = _grow(**{key: [{"ticker": "AAA", **extra}]})
    assert GVK.classify(key, {"ticker": "AAA", **extra})[0] == kind
    assert _email_kind(grow)[0] == kind == _mirror(grow)[0]


def test_an_override_to_no_decision_states_a_fixed_phrase_per_check_never_the_items_own_reason():
    # Opus confirming round 2026-12-30 finding 1: real reasons are full sentences carrying their own call
    said = "No buy decision on correlated groups today: the group check couldn't run (x)."
    own = _grow(group_held_picks=[{"ticker": "AAA", "check": "group_unread", "reason": said}])
    assert GVK.classify("group_held_picks", {"check": "group_unread", "reason": said}) == (
        "no_decision", "the correlated-group check couldn't run")
    assert "No buy decision" not in _mirror(own)[1] and "No buy decision" not in _email_kind(own)[1]
    assert _email_kind(own)[1] == "No decision by 🏠 Grow Today: the correlated-group check couldn't run."
    etf = {"ticker": "AAA", "kind": "beta_unknown",
           "reason": "Held — portfolio beta couldn't be checked: x. That's a reason to pause, not a green light."}
    held = _grow(etf_screened_out=[etf])
    assert "Held —" not in _mirror(held)[1] and "green light" not in _email_kind(held)[1]
    assert GVK.classify("trend_held_picks", {"check": "trend_unread", "reason": "r"}) == (
        "no_decision", "the S&P 500 trend couldn't be read")
    assert GVK.classify("trend_held_picks", {"check": "check_failed"})[1] == "its entry check couldn't run"
    for chk in sorted(wl._ABSTAIN_HOLD | wl._ABSTAIN_SUPPRESSION):          # every abstention has a phrase
        assert chk in GVK._CHECK_PHRASE, chk
    bare = _grow(group_held_picks=[{"ticker": "AAA", "check": "group_unread"}])
    assert "the correlated-group check couldn't run" in _mirror(bare)[1]
    assert _email_kind(bare)[1] == "No decision by 🏠 Grow Today: the correlated-group check couldn't run."
    fund = _grow(etf_screened_out=[{"ticker": "AAA", "kind": "beta_unknown"}])
    assert "the portfolio-beta check couldn't run" in _mirror(fund)[1]


def test_a_news_skip_with_no_reason_states_its_own_label_then_one_liner_on_both_surfaces():
    """N2: the "❌ Skip — Signals Disagree" item (and the legacy-conflicted one) is not a negative-news skip."""
    item = {"ticker": "AAA", "label": "❌ Skip — Signals Disagree", "one_liner": "Skip until scores align."}
    grow = _grow(news_skipped=[item])
    assert GVK.classify("news_skipped", item) == ("not_today", "❌ Skip — Signals Disagree")
    assert _mirror(grow) == ("not_today", "Not a buy today: 🏠 Grow Today holds it (❌ Skip — Signals Disagree).")
    assert _email_kind(grow) == ("not_today", "Held by 🏠 Grow Today: ❌ Skip — Signals Disagree.")
    only = {"ticker": "AAA", "one_liner": "Price fell; momentum faded."}
    assert GVK.classify("news_skipped", only) == ("not_today", "Price fell; momentum faded")
    assert GVK.classify("news_skipped", {"ticker": "AAA"}) == ("not_today", "its news reads negative")
    # a G-30 negative-news item carries its own `reason`: the page keeps "its news reads negative"
    g30 = {"ticker": "AAA", "label": "❌ Skip — Negative News", "reason": "News is negative (-0.40)."}
    assert GVK.classify("news_skipped", g30) == ("not_today", "its news reads negative")
    assert "its news reads negative" in _mirror(_grow(news_skipped=[g30]))[1]


def test_classify_never_raises_and_never_mutates():
    item = {"ticker": "AAA", "check": ["unhashable"], "reason": 5}
    before = dict(item)
    for key, it in ((None, None), ([], item), ("group_held_picks", item), ({}, 5), ("news_skipped", [1])):
        kind, why = GVK.classify(key, it)
        assert kind in (GVK.NOT_TODAY, GVK.NO_DECISION) and isinstance(why, str)
    assert item == before


def test_the_digest_carries_the_per_item_call_and_a_hand_built_old_digest_still_works():
    grow = _grow(group_held_picks=[{"ticker": "AAA", "check": "group_unread"}])
    grow["watchlist_lane"] = _lane()
    d = wm.digest(grow)
    assert d["veto_keys"] == {"AAA": "group_held_picks"}
    assert d["veto_calls"] == {"AAA": {"kind": "no_decision",
                                       "reason": "the correlated-group check couldn't run"}}
    old = {k: v for k, v in d.items() if k != "veto_calls"}                 # a digest stamped before the field
    assert wm.not_in_list(old, "AAA", None)["view"] == "not_today"          # the list's own call, never a crash
    assert wm.not_in_list(dict(d, veto_calls="x"), "AAA", None)["view"] == "not_today"
    assert wm.not_in_list(dict(d, veto_calls={"AAA": {"kind": "bogus", "reason": "r"}}), "AAA", None)[
        "view"] == "not_today"
    unread = wm.digest({"watchlist_lane": {"state": "bogus"}})
    assert unread["veto_keys"] is None and unread["veto_calls"] is None

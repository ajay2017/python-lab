"""R4 C4 (SellSizeJournalSharesSiblings, first part): the dated "Robinhood showed ..." line on a
Review trim that sits in the Act Today bucket (TRIM_TO_TARGET, TRIM_AND_TIGHTEN,
PROTECTIVE_TRIM), the way an Act card already carries it (docs/plans/r4-sell-cards.md C4).

The line is a dated fact beside the JOURNAL's size, never a size. WATCH / TIGHTEN_ONLY and any
type outside `decision_bucket._ACT_REVIEW_TYPES` get nothing; an unchecked map (None) gives
nothing, exactly as for an Act card.
"""
import ast
import pathlib

import pytest

from stock_analyzer import broker_qty_check as bq
from stock_analyzer.decision_bucket import _ACT_REVIEW_TYPES
from tests._ast_cache import parse_file_cached

pytestmark = pytest.mark.fast

ROOT = pathlib.Path(__file__).resolve().parents[1]
SYNC = "2026-11-27T16:15:00-05:00"          # Fri 4:15 PM ET
SYNC_LABEL = "Fri Nov 27, 4:15 PM ET"


def _entry(case, rh, book, stale=False, captured_at=SYNC):
    return {"case": case, "rh": rh, "book": book, "captured_at": captured_at, "stale": stale}


def _item(atype, ticker="AAA", trim_shares=3, trim_ticker=None):
    action = {"type": atype}
    if trim_shares is not None:
        action["trim_shares"] = trim_shares
    if trim_ticker is not None:
        action["trim_ticker"] = trim_ticker
    return {"_source": "review", "ticker": ticker, "action": action}


def _macro_item(trim_ticker="AAA", trim_shares=3):
    """A PROTECTIVE_TRIM card: the headline ticker is None, the subject is trim_ticker."""
    return _item("PROTECTIVE_TRIM", ticker=None, trim_ticker=trim_ticker, trim_shares=trim_shares)


_CASES = [
    ("rh_less", _entry("rh_less", 2.0, 6.0), "Robinhood showed 2 shares at "),
    ("rh_more", _entry("rh_more", 10.0, 4.0), "Robinhood showed 10 shares at "),
    ("rh_none", _entry("rh_none", 0.0, 6.0), "Robinhood showed no shares at "),
]


# ── the three Act review types x the three mismatch states ───────────────────

@pytest.mark.parametrize("atype", ["TRIM_TO_TARGET", "TRIM_AND_TIGHTEN"])
@pytest.mark.parametrize("name,entry,showed", _CASES)
def test_headline_ticker_review_trims_carry_the_partial_line(atype, name, entry, showed):
    t = bq.review_card_line(_item(atype), {"AAA": entry})
    book = bq._count(entry["book"], None)
    assert t.startswith(f"This size is from your journal's {book} shares; ")
    assert showed in t
    assert t.endswith("Fix the journal (💰 Account → Broker Sync) and the size follows.")
    assert f"at {SYNC_LABEL}" in t
    # a partial trim never says the exit is the whole position
    assert "sell every share" not in t and "whole position" not in t


@pytest.mark.parametrize("name,entry,showed", _CASES)
def test_protective_trim_resolves_its_subject_through_trim_ticker(name, entry, showed):
    t = bq.review_card_line(_macro_item("AAA"), {"AAA": entry})
    # a macro card's title is the event name, so the line itself must name the ticker
    assert t is not None and " of AAA, your journal " in t
    assert showed.replace(" at ", "").rstrip() in t


# A PROTECTIVE_TRIM is sized as a dollar slice of the book (macro_trim_target.size_trim), not a
# share of the journal count: "this size is from your journal's N shares ... the size follows"
# would be a false cause, so it gets the neutral line that names the ticker and claims no cause.
@pytest.mark.parametrize("entry,expected", [
    (_entry("rh_less", 2.0, 6.0),
     "Robinhood showed 2 shares of AAA, your journal 6 (at Fri Nov 27, 4:15 PM ET)."),
    (_entry("rh_more", 10.0, 4.0),
     "Robinhood showed 10 shares of AAA, your journal 4 (at Fri Nov 27, 4:15 PM ET)."),
    (_entry("rh_none", 0.0, 6.0),
     "Robinhood showed no shares of AAA, your journal 6 (at Fri Nov 27, 4:15 PM ET)."),
    (_entry("rh_less", 2.0, 6.0, stale=True),
     "Robinhood showed 2 shares of AAA, your journal 6 "
     "(at Fri Nov 27, 4:15 PM ET (not re-checked since))."),
])
def test_protective_trim_gets_the_neutral_line_with_exact_strings(entry, expected):
    for n in (3, 0, None):          # sized or not, the wording never claims a size source
        t = bq.review_card_line(_macro_item("AAA", trim_shares=n), {"AAA": entry})
        assert t == expected
        assert "your journal's" not in t and "size follows" not in t and "Fix the journal" not in t


def test_protective_trim_neutral_line_is_masked_and_pluralised_like_the_others():
    masked = bq.review_card_line(_macro_item("AAA"), {"AAA": _entry("rh_less", 1.0, 6.0)},
                                 fmt=lambda n: "••••••")
    assert masked == ("Robinhood showed •••••• shares of AAA, your journal •••••• "
                      "(at Fri Nov 27, 4:15 PM ET).")
    from stock_analyzer.trim_sizing import fmt_shares
    one = bq.review_card_line(_macro_item("AAA"), {"AAA": _entry("rh_more", 1.0, 0.5)},
                              fmt=fmt_shares)
    assert one.startswith("Robinhood showed 1 share of AAA, your journal 0.5 (at ")


def test_protective_trim_with_the_headline_ticker_set_still_uses_the_neutral_line():
    it = _item("PROTECTIVE_TRIM", ticker="AAA", trim_shares=3)
    t = bq.review_card_line(it, {"AAA": _entry("rh_less", 2.0, 6.0)})
    assert t.startswith("Robinhood showed 2 shares of AAA, your journal 6 (at ")


def test_the_journal_sized_types_keep_their_exact_strings():
    a = bq.review_card_line(_item("TRIM_AND_TIGHTEN"), {"AAA": _entry("rh_more", 10.0, 4.0)})
    assert a == ("This size is from your journal's 4 shares; Robinhood showed 10 shares at "
                 "Fri Nov 27, 4:15 PM ET. Fix the journal (💰 Account → Broker Sync) and the "
                 "size follows.")
    b = bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_less", 2.0, 6.0)})
    assert b == ("This size is from your journal's 6 shares; Robinhood showed 2 shares at "
                 "Fri Nov 27, 4:15 PM ET. Fix the journal (💰 Account → Broker Sync) and the "
                 "size follows.")


def test_trim_ticker_wins_over_the_headline_ticker():
    it = _item("TRIM_TO_TARGET", ticker="OTHER", trim_ticker="AAA")
    assert bq.review_card_line(it, {"AAA": _entry("rh_less", 2.0, 6.0)}) is not None
    assert bq.review_card_line(it, {"OTHER": _entry("rh_less", 2.0, 6.0)}) is None


def test_subject_is_normalised_like_the_map_keys():
    it = _item("TRIM_TO_TARGET", ticker=" aaa ")
    assert bq.review_card_line(it, {"AAA": _entry("rh_less", 2.0, 6.0)}) is not None


def test_exact_strings_for_a_sized_trim():
    t = bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_less", 2.0, 6.0)})
    assert t == ("This size is from your journal's 6 shares; Robinhood showed 2 shares at "
                 "Fri Nov 27, 4:15 PM ET. Fix the journal (💰 Account → Broker Sync) and the "
                 "size follows.")
    n = bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_none", 0.0, 6.0)})
    assert n == ("This size is from your journal's 6 shares; Robinhood showed no shares at "
                 "Fri Nov 27, 4:15 PM ET. Fix the journal (💰 Account → Broker Sync) and the "
                 "size follows.")
    u = bq.review_card_line(_item("TRIM_TO_TARGET", trim_shares=0),
                            {"AAA": _entry("rh_more", 10.0, 4.0)})
    assert u == "Robinhood showed 10 shares, your journal 4 (at Fri Nov 27, 4:15 PM ET)."


def test_sized_threshold_is_one_share():
    m = {"AAA": _entry("rh_more", 10.0, 4.0)}
    assert "This size is from your journal's" in bq.review_card_line(_item("TRIM_TO_TARGET", trim_shares=1), m)
    for n in (0, 0.5, None):
        t = bq.review_card_line(_item("TRIM_TO_TARGET", trim_shares=n), m)
        assert t.startswith("Robinhood showed 10 shares, your journal 4 (at Fri Nov 27")
        assert "size" not in t


def test_stale_wording_only_when_stale():
    t = bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_less", 2.0, 6.0, stale=True)})
    assert "4:15 PM ET (not re-checked since)" in t
    t2 = bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_less", 2.0, 6.0)})
    assert "not re-checked" not in t2


def test_the_formatter_masks_counts():
    t = bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_less", 1.0, 6.0)},
                            fmt=lambda n: "••••••")
    assert t.count("••••••") == 2 and "6" not in t and "shares" in t


# ── None cases ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("atype", ["WATCH", "TIGHTEN_ONLY", "HOLD", "", "SOMETHING_NEW", None])
def test_other_review_types_get_no_line(atype):
    assert bq.review_card_line(_item(atype), {"AAA": _entry("rh_less", 2.0, 6.0)}) is None


def test_an_unchecked_map_gives_none_like_an_act_card():
    # app passes `_bq_map.get(t) if _bq_map else None` to card_line for an Act card: a None or
    # empty map is "no line". The review entry must give the same.
    for m in (None, {}):
        assert bq.review_card_line(_item("TRIM_TO_TARGET"), m) is None
        assert bq.card_line(None, "AAA", "deterioration_trim", has_size=True) is None


def test_ticker_not_in_the_map_or_robinhood_only_gives_none():
    assert bq.review_card_line(_item("TRIM_TO_TARGET"), {"ZZZ": _entry("rh_less", 2.0, 6.0)}) is None
    assert bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": _entry("rh_only", 4.0, 0.0)}) is None


@pytest.mark.parametrize("bad", [None, "x", 3, [], {}, {"action": None}, {"action": "TRIM"},
                                 {"ticker": "AAA"}])
def test_malformed_items_never_raise(bad):
    assert bq.review_card_line(bad, {"AAA": _entry("rh_less", 2.0, 6.0)}) is None


@pytest.mark.parametrize("bad_map", ["x", 3, [], {"AAA": "x"}, {"AAA": None}])
def test_malformed_maps_never_raise(bad_map):
    assert bq.review_card_line(_item("TRIM_TO_TARGET"), bad_map) is None


# ── parity with decision_bucket ──────────────────────────────────────────────

def test_covered_review_types_equal_the_act_review_types():
    assert bq.REVIEW_TRIM_TYPES == _ACT_REVIEW_TYPES
    # and every one of them yields a line, so a new Act review type can't skip it silently
    for atype in sorted(_ACT_REVIEW_TYPES):
        assert bq.review_card_line(_item(atype), {"AAA": _entry("rh_less", 2.0, 6.0)}) is not None


# ── time context: one snapshot_label for Act cards and review cards ──────────

def _act_line(entry):
    return bq.card_line(entry, "AAA", "deterioration_trim", has_size=True)


def _rev_line(entry):
    return bq.review_card_line(_item("TRIM_TO_TARGET"), {"AAA": entry})


def test_saturday_render_of_a_friday_snapshot_reads_the_same_on_both_cards():
    # the label is a function of the capture, not of the render day (a Saturday visit)
    e = _entry("rh_less", 2.0, 6.0, stale=True)
    assert bq.snapshot_label(SYNC) == SYNC_LABEL
    for line in (_act_line(e), _rev_line(e)):
        assert f"at {SYNC_LABEL} (not re-checked since)" in line


@pytest.mark.parametrize("captured_at,label", [
    ("2026-11-01T06:30:00+00:00", "Sun Nov 1, 1:30 AM ET"),      # fall back: 1:30 AM EST
    ("2026-11-01T05:30:00+00:00", "Sun Nov 1, 1:30 AM ET"),      # the repeated hour, EDT
    ("2026-03-08T07:30:00+00:00", "Sun Mar 8, 3:30 AM ET"),      # spring forward: 3:30 AM EDT
])
def test_dst_change_day_snapshot_reads_the_same_on_both_cards(captured_at, label):
    e = _entry("rh_less", 2.0, 6.0, captured_at=captured_at)
    assert bq.snapshot_label(captured_at) == label
    assert f"at {label}" in _act_line(e)
    assert f"at {label}" in _rev_line(e)


def test_an_unreadable_capture_time_says_the_last_check_on_both():
    e = _entry("rh_less", 2.0, 6.0, captured_at="not a date")
    assert "at the last check" in _act_line(e) and "at the last check" in _rev_line(e)


# ── plain text: markdown and HTML sinks ──────────────────────────────────────

@pytest.mark.parametrize("name,entry,showed", _CASES)
def test_line_has_no_dollar_or_bold_markers(name, entry, showed):
    for item in (_item("TRIM_TO_TARGET"), _item("TRIM_AND_TIGHTEN"), _macro_item()):
        t = bq.review_card_line(item, {"AAA": entry})
        assert "$" not in t and "**" not in t and "<" not in t and ">" not in t


# ── app wiring (no test imports app.py: an AST pin) ──────────────────────────

def _review_card_fn():
    tree = parse_file_cached(ROOT / "app.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_render_review_card":
            return node
    raise AssertionError("_render_review_card not found in app.py")


def _calls(node, dotted):
    mod, fn = dotted.split(".")
    for n in ast.walk(node):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr == fn and isinstance(n.func.value, ast.Name)
                and n.func.value.id == mod):
            yield n


def _in_act_ifs(fn):
    for n in ast.walk(fn):
        if isinstance(n, ast.If):
            names = {x.id for x in ast.walk(n.test) if isinstance(x, ast.Name)}
            if "in_act" in names:
                yield n


def test_review_card_in_act_branch_calls_review_card_line_through_safe_html():
    fn = _review_card_fn()
    hits = []
    for iff in _in_act_ifs(fn):
        body = ast.Module(body=iff.body, type_ignores=[])
        calls = list(_calls(body, "broker_qty_check.review_card_line"))
        if calls:
            hits.append((iff, calls))
    assert len(hits) == 1, "exactly one `if in_act` branch calls review_card_line"
    iff, calls = hits[0]
    assert len(calls) == 1
    call = calls[0]
    # the published map and the Hide-values masker, the same names the Act card uses
    assert any(isinstance(a, ast.Name) and a.id == "_bq_map" for a in call.args)
    assert any(k.arg == "fmt" and isinstance(k.value, ast.Name) and k.value.id == "_bq_fmt"
               for k in call.keywords)
    # the line reaches the page only through _safe_html
    body = ast.Module(body=iff.body, type_ignores=[])
    safe = [c for c in ast.walk(body) if isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name) and c.func.id == "_safe_html"]
    assert safe, "the review line must be escaped with _safe_html"
    # a raising line must never drop the card
    assert any(isinstance(n, ast.Try) for n in ast.walk(body))


def test_review_card_does_not_call_review_card_line_outside_in_act():
    fn = _review_card_fn()
    inside = set()
    for iff in _in_act_ifs(fn):
        for stmt in iff.body:
            for c in _calls(stmt, "broker_qty_check.review_card_line"):
                inside.add(id(c))
    allc = {id(c) for c in _calls(fn, "broker_qty_check.review_card_line")}
    assert allc and allc == inside


def test_broker_map_and_masker_are_defined_before_both_card_renderers():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    i_map = src.index("_bq_map = broker_qty_check.ticker_map(")
    i_fmt = src.index("def _bq_fmt(_n):")
    assert i_map < src.index("def _render_act_card(") < src.index("def _render_review_card(")
    assert i_fmt < src.index("def _render_act_card(") < src.index("def _render_review_card(")

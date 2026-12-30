"""Parity: 🏠 Grow Today and the pages (📈 Analysis, 🔍 Research, the relays) derive the
news average and the earnings-days figure the SAME way from the SAME stock bundle.

Group 4 C2 (docs: c:/tmp/lane_c/group4/spec_v2.md section 6, with the LEAD CORRECTION).
Grow reads news through ``data.curate_brief_news`` -> ``daily_briefing._ticker_news_avg`` and
the earnings date through ``daily_briefing._cross_reference`` (``earnings_lookup`` built from
the bundle's own ``earnings`` field in ``build_daily_briefing``). The pages read news through
``data.curate_news_items`` -> ``entry_eligibility.news_ctx_from_items`` and the earnings date
through ``entry_eligibility._days_until``. What may differ is the bundle READ (period / time),
never the derivation; this file pins the derivation so a later edit to one side cannot drift.

Neither side delegates to the other on purpose (both live in gate files); these tests are the
only link between them. Fixtures are inline; no network, no DB, no clock (fixed ``today``).
"""
from datetime import date, timedelta

import pytest

from stock_analyzer import daily_briefing as db
from stock_analyzer import entry_eligibility as ee
from stock_analyzer.constants import EARNINGS_IMMINENT_DAYS, NYSE_HOLIDAYS
from stock_analyzer.data import curate_brief_news, curate_news_items

T = "AAA"
OTHER = "BBB"
_TODAY = date(2026, 12, 30)

_POS = [
    "AAA beats estimates and raises guidance, shares surge on great growth",
    "AAA wins record contract, analysts praise excellent outlook",
    "AAA announces strong profit gain and outstanding customer demand",
]
_NEG = [
    "AAA misses badly, shares plunge amid fraud probe and lawsuit",
    "AAA slashes outlook as losses widen, analysts warn of terrible quarter",
    "AAA faces investigation, recall and weak demand, stock crashes",
]
_MIXED = [_POS[0], _NEG[0], "AAA schedules annual meeting for shareholders", _NEG[1], _POS[1]]


def _bundle(titles, *, ts0=1_800_000, earnings=None, with_earnings=True):
    """A minimal load_all-shaped bundle: ``news_raw`` + (optionally) ``earnings``.
    Distinct timestamps and one publisher keep the curated order deterministic."""
    b = {"news_raw": [
        {"title": t, "publisher": "Reuters", "link": f"https://x/{i}",
         "providerPublishTime": ts0 + i * 3600}
        for i, t in enumerate(titles)
    ]}
    if with_earnings:
        b["earnings"] = earnings
    return b


def _grow_avg(bundle, ticker=T, extra_candidates=None):
    """Grow's news average for ``ticker``: the Brief's curated list, then ``_ticker_news_avg``."""
    cands = {ticker: bundle, **(extra_candidates or {})}
    return db._ticker_news_avg(curate_brief_news({}, cands), ticker)


def _page_avg(bundle, ticker=T):
    """The pages' news average: ``buy_decision.ticker_inputs`` curation, then the entry
    check's ``news_ctx_from_items``."""
    ctx = ee.news_ctx_from_items(curate_news_items({ticker: bundle}))
    return None if ctx is None else ctx["compound"]


# ── 1. News ──────────────────────────────────────────────────────────────────
# Exact equality, not approx: both sides take the mean as ``sum(compound) / len`` over the
# SAME per-headline list (each ``compound`` is already round(vader, 2) by curate_news_items),
# in the same order (single-ticker sort key; the stable sort keeps T's relative order even
# when another ticker is present), so the floats are bit-identical. A tolerance here would
# hide a real change of order or rounding on one side.
_MORE_THAN_CAP = [f"AAA update {i}: shares surge on strong results" if i % 2 else
                  f"AAA update {i}: shares plunge on weak results" for i in range(14)]

_NEWS_CASES = {
    "no_headlines": [],
    "all_positive": _POS,
    "all_negative": _NEG,
    "mixed": _MIXED,
    # 14 headlines > the 8 read per ticker (data._NEWS_PER_TICKER); both sides read the same 8.
    "more_than_cap": _MORE_THAN_CAP,
}


@pytest.mark.parametrize("name", list(_NEWS_CASES))
def test_news_average_same_on_grow_and_pages(name):
    b = _bundle(_NEWS_CASES[name])
    grow, page = _grow_avg(b), _page_avg(b)
    if name == "no_headlines":
        assert grow is None and page is None
    else:
        assert grow is not None and page is not None
        assert grow == page


def test_news_fixtures_are_what_they_claim():
    # Guards the fixtures themselves: a vader-lexicon change must not turn "all_negative"
    # into a neutral set and leave the parity test vacuous.
    assert _page_avg(_bundle(_POS)) > 0.05
    assert _page_avg(_bundle(_NEG)) < -0.05
    mixed = _page_avg(_bundle(_MIXED))
    assert mixed is not None and _page_avg(_bundle(_NEG)) < mixed < _page_avg(_bundle(_POS))


def test_news_average_more_than_cap_reads_eight_on_both_sides():
    b = _bundle(_MORE_THAN_CAP)
    assert len(_MORE_THAN_CAP) > 8
    assert sum(i["ticker"] == T for i in curate_brief_news({}, {T: b})) == 8
    assert len(curate_news_items({T: b})) == 8
    assert _grow_avg(b) == _page_avg(b)


def test_news_average_unaffected_by_another_tickers_headlines_on_grow_side():
    # Grow's list carries every candidate's headlines; the average filters on the ticker.
    # The other name's headlines are fresher (they would lead the recency sort).
    b = _bundle(_MIXED)
    other = _bundle(["BBB beats estimates, shares surge", "BBB misses, shares plunge amid fraud"],
                    ts0=9_000_000)
    assert _grow_avg(b, extra_candidates={OTHER: other}) == _page_avg(b)
    # And the same headline text on both tickers stays per-ticker (per_ticker=True).
    shared = _bundle(_NEG, ts0=9_000_000)
    assert _grow_avg(b, extra_candidates={OTHER: shared}) == _page_avg(b)
    assert _grow_avg(shared, ticker=OTHER, extra_candidates={T: b}) == _page_avg(shared, ticker=OTHER)


# ── 2. Earnings ──────────────────────────────────────────────────────────────
def _earnings_lookup(held_data, grow_composites):
    """The earnings_lookup exactly as ``build_daily_briefing`` builds it (daily_briefing.py,
    "Build a unified earnings_lookup from held_data + grow_composites"): held first, then the
    grow bundles with setdefault; a falsy ``earnings`` adds nothing."""
    lookup: dict = {}
    for _t, _d in (held_data or {}).items():
        _ed = (_d or {}).get("earnings")
        if _ed:
            lookup[_t] = _ed
    for _t, _d in (grow_composites or {}).items():
        _ed = (_d or {}).get("earnings")
        if _ed:
            lookup.setdefault(_t, _ed)
    return lookup


def _grow_earn_days(bundle, today=_TODAY, *, held=False):
    held_data = {T: bundle} if held else {}
    grow_composites = {} if held else {T: bundle}
    xref = db._cross_reference(
        T, {}, None, [], held_data, today,
        earnings_lookup=_earnings_lookup(held_data, grow_composites))
    return xref["earn_days"]


def _page_earn_days(bundle, today=_TODAY):
    return ee._days_until(bundle.get("earnings"), today)


_IN_WINDOW = (_TODAY + timedelta(days=3)).isoformat()
_AT_EDGE = (_TODAY + timedelta(days=EARNINGS_IMMINENT_DAYS)).isoformat()
_JUST_OUTSIDE = (_TODAY + timedelta(days=EARNINGS_IMMINENT_DAYS + 1)).isoformat()
_FAR = (_TODAY + timedelta(days=60)).isoformat()

_EARN_CASES = {
    "in_window": (_IN_WINDOW, 3),
    "today": (_TODAY.isoformat(), 0),
    "window_edge": (_AT_EDGE, EARNINGS_IMMINENT_DAYS),
    "just_outside_window": (_JUST_OUTSIDE, EARNINGS_IMMINENT_DAYS + 1),
    "far_outside_window": (_FAR, 60),
    "past": ((_TODAY - timedelta(days=2)).isoformat(), -2),
    "with_time_part": (_IN_WINDOW + "T21:00:00", 3),
    "garbage": ("soon", None),
    "garbage_date_like": ("2026-13-45", None),
    "empty_string": ("", None),
    "none": (None, None),
}


@pytest.mark.parametrize("name", list(_EARN_CASES))
def test_earn_days_same_on_grow_and_pages(name):
    raw, expected = _EARN_CASES[name]
    b = _bundle([], earnings=raw)
    grow, page = _grow_earn_days(b), _page_earn_days(b)
    assert grow == page == expected


def test_earn_days_missing_field_is_none_on_both_sides():
    b = _bundle([], with_earnings=False)          # no "earnings" key at all
    assert "earnings" not in b
    assert _grow_earn_days(b) is None and _page_earn_days(b) is None


@pytest.mark.parametrize("name", ["in_window", "past", "garbage"])
def test_earn_days_same_when_the_name_is_held(name):
    # A held name's bundle reaches the lookup through held_data (the other leg of the loop).
    raw, _ = _EARN_CASES[name]
    b = _bundle([], earnings=raw)
    assert _grow_earn_days(b, held=True) == _page_earn_days(b)


@pytest.mark.parametrize("today", [
    date(2026, 12, 26),    # Saturday
    date(2026, 12, 27),    # Sunday
    date(2027, 3, 14),     # DST (spring forward) Sunday
    date(2026, 11, 1),     # DST (fall back) Sunday
])
def test_earn_days_same_on_non_trading_and_dst_todays(today):
    for off in (-3, 0, 1, EARNINGS_IMMINENT_DAYS, EARNINGS_IMMINENT_DAYS + 1):
        b = _bundle([], earnings=(today + timedelta(days=off)).isoformat())
        assert _grow_earn_days(b, today) == _page_earn_days(b, today) == off


# ── 3. The two ``_days_until`` helpers agree ──────────────────────────────────
def _todays():
    holidays = [date.fromisoformat(h) for h in sorted(NYSE_HOLIDAYS)]
    return {
        "weekday": date(2026, 12, 30),
        "saturday": date(2026, 12, 26),
        "sunday": date(2026, 12, 27),
        "dst_spring_2026": date(2026, 3, 8),
        "dst_fall_2026": date(2026, 11, 1),
        "dst_spring_2027": date(2027, 3, 14),
        "dst_fall_2027": date(2027, 11, 7),
        "month_end": date(2026, 12, 31),
        "leap_day": date(2028, 2, 29),
        **{f"holiday_{h.isoformat()}": h for h in holidays},
    }


def _inputs_for(today):
    out = []
    for off in (-400, -31, -1, 0, 1, 7, 8, 30, 400):
        d = today + timedelta(days=off)
        iso = d.isoformat()
        out += [
            (iso, off),                            # date only
            (iso + "T09:30:00", off),              # time part (ISO T)
            (iso + " 09:30:00", off),              # time part (space)
            (iso + "T09:30:00-05:00", off),        # time part with offset
            (iso + "T21:00:00+00:00", off),        # UTC stamp: only the date part counts
            (d, off),                              # a date object
        ]
    return out


_GARBAGE = [None, "", " ", "soon", "TBD", "2026-13-45", "2026-02-30", "26-12-30", "2026/12/30", 0, 20261230.5]


@pytest.mark.parametrize("label", list(_todays()))
def test_days_until_helpers_agree_on_the_date_grid(label):
    today = _todays()[label]
    for raw, off in _inputs_for(today):
        got_db, got_ee = db._days_until(raw, today), ee._days_until(raw, today)
        assert got_db == got_ee == off, (label, raw, got_db, got_ee)


@pytest.mark.parametrize("label", ["weekday", "saturday", "dst_spring_2027"])
def test_days_until_helpers_agree_on_garbage(label):
    today = _todays()[label]
    for raw in _GARBAGE:
        assert db._days_until(raw, today) == ee._days_until(raw, today), (label, raw)
    # the clear-cut garbage is None on both
    for raw in (None, "", "soon", "TBD", "2026-13-45", "2026-02-30"):
        assert db._days_until(raw, today) is None and ee._days_until(raw, today) is None


def test_holiday_grid_is_not_empty():
    # The holiday todays come from constants; guard against the parametrization going vacuous.
    assert sum(1 for k in _todays() if k.startswith("holiday_")) == len(NYSE_HOLIDAYS) > 0

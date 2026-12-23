"""YahooCloseLagNoFallback C2: one per-name stop line for the holdings whose stop is
built without a daily bar Yahoo has not published (behind) or with a trading day
missing from the price history (gap). Lead-written first (TDD); the module is
`stock_analyzer/behind_stop_line.py` (spec c:/tmp/yahoo_lag/c2_planner_spec.md +
ADDENDUM). Synthetic Home dicts only; the pipeline test is in the wiring file."""
from __future__ import annotations

import re
from datetime import date, datetime

import pytest

from stock_analyzer import behind_stop_line as bsl
from stock_analyzer import constants as C
from stock_analyzer import market_time

D = date
TUE_1222, WED_1223, THU_1224 = D(2026, 12, 22), D(2026, 12, 23), D(2026, 12, 24)
MON_1221 = D(2026, 12, 21)


def _floor(state="applied", value=200.0, row_as_of=MON_1221, reason=""):
    return {"state": state, "value": value, "set_on": None, "reason": reason, "note": "",
            "row_as_of": row_as_of, "computed": None}


def _carry(state="n/a", value=None, set_on=None, reason=""):
    return {"state": state, "value": value, "set_on": set_on, "reason": reason, "note": "",
            "row_as_of": None, "computed": None, "binding": None}


def _res(stop=212.40, *, last=MON_1221, basis="partial", ep="ok", floor=None, carry=None,
         gap_held=False, gap_days=(), left=None, trailing=190.0, buy_day=False):
    r = {"ticker": "X", "stop": stop, "basis": basis, "label": "Partial history",
         "note": "history ends 2026-12-21", "binding": "trailing",
         "last_session": last, "episode_status": ep, "degraded": basis != "full",
         "floor": floor if floor is not None else _floor(),
         "carry": carry if carry is not None else _carry(),
         "components": {"entry": 150.0, "trailing": trailing, "ratchet": None},
         "history_gaps": tuple(gap_days), "gap_held": gap_held,
         "gap_days": tuple(gap_days), "gap_sessions_left": left,
         "buy_day": buy_day, "fell_back": True}
    return r


# ── the behind rule ──────────────────────────────────────────────────────────
def test_missing_session_is_previous_trading_day():
    assert bsl.missing_session(WED_1223) == TUE_1222
    assert bsl.missing_session(D(2026, 12, 26)) == THU_1224   # Sat after Christmas
    assert bsl.missing_session(D(2026, 12, 25)) == THU_1224   # the holiday itself
    assert bsl.missing_session(D(2026, 12, 28)) == THU_1224   # Mon


@pytest.mark.parametrize("last, behind", [
    (TUE_1222, False),            # == M: not behind
    (MON_1221, True),             # prev(M)
    (D(2026, 12, 18), True),      # prev(prev(M))
])
def test_is_behind_boundary(last, behind):
    assert bsl.is_behind(_res(last=last), WED_1223) is behind


@pytest.mark.parametrize("bad", [None, {}, {"basis": "partial"}, "x", 3,
                                 {"basis": "partial", "last_session": "nope"}])
def test_is_behind_never_raises(bad):
    assert bsl.is_behind(bad, WED_1223) is False


@pytest.mark.parametrize("kw", [
    {"basis": "prior_session"},
    {"basis": "unavailable", "stop": None},
    {"basis": "full"},
    {"ep": "mismatch"},
    {"buy_day": True, "basis": "buy_day"},
])
def test_never_a_row(kw):
    v = bsl.split({"ANT": _res(**kw)}, {}, WED_1223)
    assert v["rows"] == []


def test_buy_day_path_is_never_a_row():
    r = _res()
    r["buy_day_path"] = True
    assert bsl.split({"ANT": r}, {}, WED_1223)["rows"] == []


# ── the split ────────────────────────────────────────────────────────────────
def test_rows_and_rest_partition_the_approx_rows():
    hs = {"ANT": _res(),                                       # behind -> row
          "CRWD": _res(last=TUE_1222),                         # partial, has M -> rest
          "OKTA": _res(basis="prior_session"),                 # -> rest
          "META": _res(basis="full", last=TUE_1222)}           # not approx at all
    v = bsl.split(hs, {}, WED_1223)
    assert [r["ticker"] for r in v["rows"]] == ["ANT"]
    assert sorted(t for t, _l, _n in v["rest"]) == ["CRWD", "OKTA"]
    assert v["tickers"] == frozenset({"ANT"})
    assert v["missing"] == TUE_1222


def test_manual_only_name_is_never_a_row():
    hs = {"ANT": _res(stop=None, basis="unavailable")}
    v = bsl.split(hs, {"ANT": {"stop_price": 100.0}}, WED_1223)
    assert v["rows"] == [] and v["tier"] is None


def test_no_rows_view():
    v = bsl.split({"META": _res(basis="full", last=TUE_1222)}, {}, WED_1223)
    assert v["rows"] == [] and v["tier"] is None and v["missing"] is None
    assert v["tickers"] == frozenset()
    assert bsl.home_markdown(v) is None
    assert bsl.email_lines(v) == []


@pytest.mark.parametrize("floor, carry, stop, kind", [
    (_floor("applied", 212.40), None, 212.40, "held"),
    (_floor("not_binding", 200.0), None, 212.40, "held"),
    (_floor("not_binding", 212.40), None, 212.40, "held"),               # equal counts
    (_floor("not_binding", 212.41), None, 212.40, "short"),              # composed < floor
    (_floor("invalid", 200.0, reason="trades: shares changed"), None, 212.40, "short"),
    (_floor("unreadable", None, reason="floor check failed (KeyError)"), None, 212.4, "short"),
    (_floor("unreadable", None, reason="db read failed"), None, 212.40, "short"),
    (_floor("none", None, row_as_of=None), None, 212.40, "short"),
    (_floor("none", None, reason="future_row: saved row is dated 2026-12-24"), None, 212.4,
     "short"),
    (_floor("n/a", None, row_as_of=None), None, 212.40, "short"),
    (_floor("invalid", 200.0, reason="history: mismatch"),
     _carry("applied", 212.40, set_on=MON_1221), 212.40, "carried"),
])
def test_floor_state_matrix(floor, carry, stop, kind):
    r = _res(stop=stop, floor=floor, carry=carry)
    v = bsl.split({"ANT": r}, {}, WED_1223)
    assert [x["kind"] for x in v["rows"]] == [kind]
    assert v["tier"] == ("info" if kind == "held" else "warning")


def test_missing_floor_key_is_short():
    r = _res()
    r.pop("floor")
    v = bsl.split({"ANT": r}, {}, WED_1223)
    assert [x["kind"] for x in v["rows"]] == ["short"]


@pytest.mark.parametrize("floor, want", [
    (_floor("none", None, row_as_of=None), "none is saved for this position yet"),
    (_floor("none", None, reason="future_row: saved row is dated 2026-12-24"),
     "the saved one is dated after today"),
    (_floor("invalid", 1.0, reason="trades: x"), "your trades in this position changed"),
    (_floor("unreadable", None, reason="floor check failed (KeyError)"),
     "the saved-stop check failed"),
    (_floor("unreadable", None, reason="db"), "the saved stops couldn't be read"),
    (_floor("n/a", None), "no saved stop applies to it"),
])
def test_short_reasons(floor, want):
    v = bsl.split({"ANT": _res(floor=floor)}, {}, WED_1223)
    assert want in v["rows"][0]["reason"]


def test_manual_wins_is_the_shown_stop():
    v = bsl.split({"ANT": _res(stop=212.40, floor=_floor("not_binding", 200.0))},
                  {"ANT": {"stop_price": 215.0}}, WED_1223)
    row = v["rows"][0]
    assert row["stop"] == 215.0 and row["is_manual"] is True and row["kind"] == "held"
    assert "(your stop)" in bsl.home_markdown(v)


def test_split_never_raises_on_garbage():
    for hs in (None, [], "x", {"ANT": None}, {"ANT": {"basis": "partial", "stop": "x"}}):
        v = bsl.split(hs, None, WED_1223)
        assert v["rows"] == []


# ── the gap cause ────────────────────────────────────────────────────────────
def _gap(stop=212.40, left=30, **kw):
    kw.setdefault("last", WED_1223)
    return _res(stop=stop, gap_held=True, gap_days=(TUE_1222,), left=left, **kw)


def test_gap_row_on_1224():
    v = bsl.split({"META": _gap()}, {}, THU_1224)
    row = v["rows"][0]
    assert row["causes"] == frozenset({"gap"}) and row["kind"] == "held"
    md = bsl.home_markdown(v)
    assert "is missing Tue Dec 22 (a trading day)" in md
    assert "within 30 more sessions" in md


def test_gap_prior_session_stays_in_rest():
    v = bsl.split({"ANT": _gap(basis="prior_session")}, {}, THU_1224)
    assert v["rows"] == [] and [t for t, _l, _n in v["rest"]] == ["ANT"]


def test_notrail_kind():
    v = bsl.split({"MU": _gap(trailing=None, floor=_floor("none", None, row_as_of=None))},
                  {}, THU_1224)
    assert v["rows"][0]["kind"] == "notrail" and v["tier"] == "warning"
    assert "no trailing part today" in bsl.home_markdown(v)


def test_mix_across_names_each_sentence_names_its_own():
    hs = {"ANT": _res(last=MON_1221),                    # behind on 12-23
          "META": _gap(last=MON_1221)}                   # both causes
    hs["OKTA"] = _gap(last=TUE_1222)                     # gap only (as_of 12-23, M=12-22)
    v = bsl.split(hs, {}, WED_1223)
    md = bsl.home_markdown(v)
    assert "Stops today for 3 holdings: Yahoo's daily price history is incomplete." in md
    nobar = next(s for s in md.split("\n") if "No daily bar for" in s)
    miss = next(s for s in md.split("\n") if "missing in:" in s)
    assert "ANT" in nobar and "META" in nobar and "OKTA" not in nobar
    assert "META" in miss and "OKTA" in miss and "ANT" not in miss


def test_gap_k_is_max_and_singular_at_one():
    hs = {"META": _gap(left=1), "OKTA": _gap(left=1)}
    md = bsl.home_markdown(bsl.split(hs, {}, THU_1224))
    assert "within 1 more session." in md or "within 1 more session " in md
    hs["SNOW"] = _gap(left=7)
    assert "within 7 more sessions" in bsl.home_markdown(bsl.split(hs, {}, THU_1224))


def test_gap_plural_days():
    r = _gap()
    r["gap_days"] = (D(2026, 12, 18), TUE_1222)
    md = bsl.home_markdown(bsl.split({"META": r}, {}, THU_1224))
    assert "Fri Dec 18" in md and "Tue Dec 22" in md and "trading days" in md


def test_gap_empty_days_fallback():
    r = _gap()
    r["gap_days"] = ()
    md = bsl.home_markdown(bsl.split({"META": r}, {}, THU_1224))
    assert "a missing trading day" in md


# ── wording pins ─────────────────────────────────────────────────────────────
_BANNED = ("broker", "approximate", " yet", "clears", "once Yahoo publishes")


def _views():
    return [bsl.split({"ANT": _res(), "CRWD": _res(floor=_floor("invalid", 1.0,
                                                               reason="trades: x"))},
                      {"ANT": {"stop_price": 215.0}}, WED_1223),
            bsl.split({"META": _gap(), "MU": _gap(trailing=None,
                                                  floor=_floor("none", None,
                                                               row_as_of=None))},
                      {}, THU_1224)]


def test_home_text_pins():
    for v in _views():
        md = bsl.home_markdown(v)
        assert md.startswith("🕒 **Stops today for ")
        assert "The stop check in 🔴 Act Today uses the stops below." in md
        assert not re.search(r"(?<!\\)\$", md), md
        for w in _BANNED:
            assert w not in md.replace("none is saved for this position yet", ""), (w, md)


def test_email_text_pins():
    for v in _views():
        lines = bsl.email_lines(v)
        assert lines and lines[0].startswith("Stops today for ")
        text = "\n".join(lines)
        assert "\\$" not in text and "**" not in text
        assert not re.search(r"\d:\d\d", text)
        assert "This email's stop check used these stops." in text
        assert lines[-1].startswith("🏠 Home re-reads Yahoo at most every "
                                    f"{C.HELD_STOP_STALE_REFETCH_SEC // 60} minutes")


def test_held_line_dates_the_floor():
    md = bsl.home_markdown(bsl.split({"ANT": _res()}, {}, WED_1223))
    assert "At or above the app's Mon Dec 21 stop:" in md
    assert "**ANT** \\$212.40" in md


def test_mixed_floor_dates():
    hs = {"ANT": _res(), "CRWD": _res(floor=_floor("applied", 212.40,
                                                    row_as_of=D(2026, 12, 18)))}
    md = bsl.home_markdown(bsl.split(hs, {}, WED_1223))
    assert "At or above the app's last saved full-history stop (Mon Dec 21 unless noted):" in md
    assert "(from Fri Dec 18)" in md


# ── email footer ─────────────────────────────────────────────────────────────
def test_email_footer_equals_plain_notes_without_rows():
    from stock_analyzer import young_holding_stop as yhs
    hs = {"OKTA": _res(basis="prior_session"), "META": _res(basis="full", last=TUE_1222)}
    for ms in ({}, None):
        assert bsl.email_footer_lines(hs, ms, WED_1223) == yhs.plain_notes(hs, ms)


def test_email_footer_drops_the_rows_own_notes():
    hs = {"ANT": _res(), "OKTA": _res(basis="prior_session")}
    out = bsl.email_footer_lines(hs, {}, WED_1223)
    assert out[0].startswith("Stops today for 1 holding:")
    assert any(x.startswith("OKTA") for x in out)
    assert not any(x.startswith("ANT") for x in out)


def test_email_footer_never_raises():
    for hs in (None, "x", {"ANT": None}):
        assert isinstance(bsl.email_footer_lines(hs, None, WED_1223), list)


# ── read times ───────────────────────────────────────────────────────────────
def _ts(y, m, d, hh, mm):
    # pytz zones must be localized: tzinfo=ET reads the LMT offset (-4:56), not EST / EDT
    return market_time.ET.localize(datetime(y, m, d, hh, mm)).timestamp()


def _entry(fetched_at, et_date=WED_1223, stale=True, failed_at=None):
    return {"et_date": et_date, "bucket": 0, "fetched_at": fetched_at, "stale": stale,
            "last_df": None, "failed_at": failed_at}


def test_read_times_filters_and_window():
    k = C.HELD_STOP_STALE_REFETCH_SEC
    t1, t2 = _ts(2026, 12, 23, 14, 31), _ts(2026, 12, 23, 14, 35)
    state = {("ANT", "3y"): _entry(t1), ("CRWD", "3y"): _entry(t2),
             ("META", "3y"): _entry(t1 - 3000),                    # not in tickers
             ("OKTA", "3y"): _entry(t1 - 3000, stale=False),       # fresh
             ("SNOW", "3y"): _entry(t1 - 3000, et_date=MON_1221),  # another day
             ("NOW", "3y"): _entry(t1 - 3000, failed_at=t1),       # a failed read
             ("DDOG", "3y"): _entry(float("nan"))}
    rt = bsl.read_times(state, frozenset({"ANT", "CRWD", "OKTA", "SNOW", "NOW", "DDOG"}),
                        WED_1223, t2 + 1)
    assert rt["last"] == datetime.fromtimestamp(t2, market_time.ET)
    assert rt["next"] == datetime.fromtimestamp(t1 + k, market_time.ET)
    assert bsl.read_times(state, frozenset({"ANT"}), WED_1223, t1 + k) is None   # next <= now
    assert bsl.read_times({}, frozenset({"ANT"}), WED_1223, t1) is None
    assert bsl.read_times(None, frozenset({"ANT"}), WED_1223, t1) is None


@pytest.mark.parametrize("day", [D(2027, 3, 12), D(2027, 3, 15), D(2026, 11, 2)])
def test_read_times_dst(day):
    t1 = _ts(day.year, day.month, day.day, 10, 0)
    rt = bsl.read_times({("ANT", "3y"): _entry(t1, et_date=day)}, frozenset({"ANT"}),
                        day, t1 + 60)
    assert (rt["last"].hour, rt["last"].minute) == (10, 0)
    md = bsl.home_markdown(bsl.split({"ANT": _res(last=D(2026, 12, 18))}, {}, WED_1223),
                           read_times=rt)
    assert "last read 10:00 AM ET" in md and "next on the first Home load from 10:15 AM ET" \
        in md


def test_without_read_times_the_line_ends_plainly():
    md = bsl.home_markdown(bsl.split({"ANT": _res()}, {}, WED_1223))
    assert md.rstrip().endswith("while this shows.")


# ── review round 1, B1: a manual stop that wins on a non-held row ────────────
_APP_ONLY = ("can be lower", "held by the stop carried", "no trailing part",
             "built from the price history", "built with its trailing part")


@pytest.mark.parametrize("res", [
    _res(stop=100.0, floor=_floor("invalid", 90.0, reason="trades: x")),            # short
    _res(stop=50.0, floor=_floor("invalid", 1.0, reason="history: x"),
         carry=_carry("applied", 50.0, set_on=MON_1221)),                           # carried
    _res(stop=100.0, last=WED_1223, gap_held=True, gap_days=(TUE_1222,), left=30,
         trailing=None, floor=_floor("none", None, row_as_of=None)),                # notrail
])
def test_manual_win_on_a_non_held_row_states_the_owner_stop(res):
    as_of = THU_1224 if res["gap_held"] else WED_1223
    manual = 110.0 if res["stop"] == 100.0 else 60.0
    v = bsl.split({"AAA": res}, {"AAA": {"stop_price": manual}}, as_of)
    row = v["rows"][0]
    assert row["stop"] == manual and row["is_manual"] is True
    md = next(s for s in bsl.home_markdown(v).split("\n") if "**AAA**" in s)
    em = next(s for s in bsl.email_lines(v) if s.startswith("AAA "))
    auto = f"{res['stop']:.2f}"
    assert "your stop is in force" in md and f"\\${auto}" in md, md
    assert "your stop is in force" in em and f"${auto}" in em, em
    for w in _APP_ONLY:
        assert w not in md and w not in em, (w, md, em)
    assert v["tier"] == "warning"


def test_manual_losing_on_a_short_row_keeps_the_app_text():
    v = bsl.split({"AAA": _res(stop=100.0, floor=_floor("invalid", 90.0,
                                                        reason="trades: x"))},
                  {"AAA": {"stop_price": 95.0}}, WED_1223)
    md = bsl.home_markdown(v)
    assert "your stop is in force" not in md and "can be lower" in md


def test_mixed_floor_dates_name_the_reference_date():
    hs = {"ANT": _res(), "CRWD": _res(floor=_floor("applied", 212.40,
                                                    row_as_of=D(2026, 12, 18)))}
    md = bsl.home_markdown(bsl.split(hs, {}, WED_1223))
    assert "(Mon Dec 21 unless noted)" in md

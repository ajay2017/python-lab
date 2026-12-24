"""stock_analyzer.cash_as_of -- does the broker cash row's own SnapTrade refresh
stamp say Robinhood's cash figure is an older copy than its save time?
(LeverageLimits C5-1, CashAsOfFrozenConnection, docs/plans/c5-frozen-cash.md.)

Pure decision from the cash row alone: hand entry / legacy row / current copy ->
no floor; a stamp older than the save time -> FLOORED (floor = the stamp); a
broker row whose stamp key is present but empty or unreadable -> UNREAD (the one
fail-closed case, owner Q1).
"""
import ast
import datetime
import sys
from pathlib import Path

import pandas as pd
import pytest

from stock_analyzer import cash_as_of as ca
from stock_analyzer.broker_frame import BROKER_CASH_NOTE
from stock_analyzer.constants import (
    ACCOUNT_CASH_STALE_DAYS, SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS,
)

pytestmark = pytest.mark.fast

# Save time S = Tue 2026-12-22 11:15 ET = 16:15Z.
S = pd.Timestamp("2026-12-22T16:15:00Z")
ROOT = Path(__file__).resolve().parent.parent


def _rec(stamp="__absent__", note=BROKER_CASH_NOTE, updated_at=None):
    r = {"cash_balance": -4000.0, "note": note,
         "updated_at": (updated_at if updated_at is not None else S.isoformat())}
    if stamp != "__absent__":
        r[ca.AS_OF_KEY] = stamp
    return r


# ---------------------------------------------------------------- A1 decide
@pytest.mark.parametrize("rec", [None, {}, [], "x", 5])
def test_decide_no_record_is_none(rec):
    d = ca.decide(rec)
    assert d["state"] == ca.NONE and d["floor"] is None and d["reason"] is None


@pytest.mark.parametrize("note", ["Manual", None, "", "Synced via SnapTrade", "anything else"])
def test_decide_hand_entry_wins_even_with_a_stamp(note):
    d = ca.decide(_rec(stamp="2026-12-21T01:00:00Z", note=note))
    assert d["state"] == ca.HAND and d["floor"] is None


def test_decide_broker_note_with_whitespace_still_broker():
    d = ca.decide(_rec(stamp=S.isoformat(), note="  " + BROKER_CASH_NOTE + " "))
    assert d["state"] == ca.CURRENT


def test_decide_key_absent_is_legacy():
    d = ca.decide(_rec())
    assert d["state"] == ca.LEGACY and d["floor"] is None and d["reason"] is None


@pytest.mark.parametrize("stamp", [None, "", "   ", "2026-12-21", "20261221",
                                   "garbage", True, False, float("nan"), 5, 1.5, [], {}])
def test_decide_present_but_empty_or_unreadable_is_unread(stamp):
    d = ca.decide(_rec(stamp=stamp))
    assert d["state"] == ca.UNREAD and d["floor"] is None
    assert d["reason"] == ca.UNREAD_REASON


def test_decide_pd_nat_stamp_is_unread():
    assert ca.decide(_rec(stamp=pd.NaT))["state"] == ca.UNREAD


@pytest.mark.parametrize("upd", ["x", "", "garbage"])
def test_decide_unreadable_updated_at_is_unread_with_date_reason(upd):
    r = _rec(stamp=S.isoformat())
    r["updated_at"] = upd
    d = ca.decide(r)
    assert d["state"] == ca.UNREAD and d["reason"] == ca.DATE_UNREADABLE_REASON


def test_decide_missing_or_none_updated_at_is_unread_with_date_reason():
    r = _rec(stamp=S.isoformat())
    r["updated_at"] = None
    assert ca.decide(r)["reason"] == ca.DATE_UNREADABLE_REASON
    del r["updated_at"]
    assert ca.decide(r)["reason"] == ca.DATE_UNREADABLE_REASON


def test_decide_stamp_equal_to_save_is_current():
    d = ca.decide(_rec(stamp=S.isoformat()))
    assert d["state"] == ca.CURRENT and d["floor"] is None


def test_decide_stamp_after_save_is_current():
    assert ca.decide(_rec(stamp=(S + pd.Timedelta(seconds=1)).isoformat()))["state"] == ca.CURRENT


H36 = pd.Timedelta(hours=SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS)


def test_decide_stamp_one_second_before_save_is_current():
    # the 2026-12-24 cash read: the cash is live under a stamp a few hours old
    d = ca.decide(_rec(stamp=(S - pd.Timedelta(seconds=1)).isoformat()))
    assert d["state"] == ca.CURRENT and d["floor"] is None


def test_decide_exactly_36_hours_before_save_is_current_and_one_second_more_is_floored():
    assert ca.decide(_rec(stamp=(S - H36).isoformat()))["state"] == ca.CURRENT
    stamp = S - H36 - pd.Timedelta(seconds=1)
    d = ca.decide(_rec(stamp=stamp.isoformat()))
    assert d["state"] == ca.FLOORED and d["reason"] is None
    assert pd.Timestamp(d["floor"]) == stamp
    assert isinstance(d["floor"], str) and d["floor"].endswith("+00:00")


def test_decide_23_and_a_half_hours_before_save_is_current():
    assert ca.decide(_rec(stamp=(S - pd.Timedelta(hours=23.5)).isoformat()))["state"] == ca.CURRENT


def test_decide_naive_stamp_is_read_as_utc_across_the_boundary():
    # S = 2026-12-22 16:15Z: 36 h before it is 2026-12-21 04:15 (naive = UTC)
    assert ca.decide(_rec(stamp="2026-12-21T04:15:00"))["state"] == ca.CURRENT
    d = ca.decide(_rec(stamp="2026-12-21T04:14:59"))
    assert d["state"] == ca.FLOORED
    assert pd.Timestamp(d["floor"]) == pd.Timestamp("2026-12-21T04:14:59Z")


def test_decide_unread_cases_stay_unread_at_any_age():
    for stamp in (None, "", "2026-12-21", "20261221"):
        for upd in (S, S - pd.Timedelta(days=30)):
            r = _rec(stamp=stamp, updated_at=upd.isoformat())
            assert ca.decide(r)["state"] == ca.UNREAD, (stamp, upd)


def test_decide_stamp_with_et_offset_is_normalised_to_utc():
    d = ca.decide(_rec(stamp="2026-12-20T20:22:00-05:00"))
    assert d["state"] == ca.FLOORED
    assert pd.Timestamp(d["floor"]) == pd.Timestamp("2026-12-21T01:22:00Z")
    assert d["floor"].endswith("+00:00")


def test_decide_accepts_datetime_objects():
    stamp = datetime.datetime(2026, 12, 20, 1, 22, tzinfo=datetime.timezone.utc)
    r = _rec(stamp=stamp)
    r["updated_at"] = S.to_pydatetime()
    assert ca.decide(r)["state"] == ca.FLOORED


def test_decide_never_raises_on_junk():
    class Boom:
        def __str__(self):
            raise RuntimeError("no")

        def __bool__(self):
            raise RuntimeError("no")

    for junk in (Boom(), object(), b"x", {"a": 1}, 3 + 4j):
        for rec in ({ca.AS_OF_KEY: junk, "note": BROKER_CASH_NOTE, "updated_at": junk},
                    {ca.AS_OF_KEY: junk, "note": junk},
                    {"note": junk, "updated_at": S.isoformat()}):
            out = ca.decide(rec)
            assert out["state"] in ca.STATES


def test_states_constant_is_exhaustive():
    assert set(ca.STATES) == {ca.NONE, ca.HAND, ca.LEGACY, ca.CURRENT, ca.FLOORED, ca.UNREAD}


# ---------------------------------------------------------------- A2 parse_check
@pytest.mark.parametrize("chk", [None, "x", 5, [], {}, {"state": "bogus"},
                                 {"state": "floored", "floor": None},
                                 {"state": "floored", "floor": "junk"},
                                 {"state": "floored"}])
def test_parse_check_invalid_fails_closed(chk):
    st, floor, why = ca.parse_check(chk)
    assert st == ca.UNREAD and floor is None and why == ca.UNREAD_REASON


def test_parse_check_unread_keeps_its_own_reason():
    st, floor, why = ca.parse_check({"state": ca.UNREAD, "reason": ca.DATE_UNREADABLE_REASON})
    assert (st, floor, why) == (ca.UNREAD, None, ca.DATE_UNREADABLE_REASON)
    st, floor, why = ca.parse_check({"state": ca.UNREAD})
    assert (st, floor, why) == (ca.UNREAD, None, ca.UNREAD_REASON)


@pytest.mark.parametrize("state", [ca.NONE, ca.HAND, ca.LEGACY, ca.CURRENT])
def test_parse_check_no_floor_states_pass_through(state):
    assert ca.parse_check({"state": state, "floor": None, "reason": None}) == (state, None, None)


def test_parse_check_floored_round_trips():
    d = ca.decide(_rec(stamp="2026-12-20T01:22:00Z"))
    st, floor, why = ca.parse_check(d)
    assert st == ca.FLOORED and why is None
    assert floor == pd.Timestamp("2026-12-20T01:22:00Z") and floor.tzinfo is not None


def test_parse_check_never_raises_on_junk():
    class Boom:
        def get(self, *a):
            raise RuntimeError("no")

    assert ca.parse_check(Boom())[0] == ca.UNREAD
    assert ca.parse_check({"state": object(), "floor": object()})[0] == ca.UNREAD


# ---------------------------------------------------------------- A3 wording
def test_floor_text_et_no_zero_padding():
    floor = pd.Timestamp("2026-12-21 20:22", tz="America/New_York")
    assert ca.floor_text(floor) == "Mon Dec 21, 8:22 PM ET"
    assert ca.floor_text(floor.tz_convert("UTC")) == "Mon Dec 21, 8:22 PM ET"
    assert ca.floor_text(floor.isoformat()) == "Mon Dec 21, 8:22 PM ET"


def test_floor_text_matches_the_connection_banner_format():
    # same shape as broker_connection._fmt_et (not imported by cash_as_of)
    from stock_analyzer import broker_connection as bc
    for s in ("2026-12-21 20:22", "2026-03-09 09:05", "2026-12-22 00:00", "2026-12-22 12:00"):
        t = pd.Timestamp(s, tz="America/New_York")
        assert ca.floor_text(t) == bc._fmt_et(t.to_pydatetime())


@pytest.mark.parametrize("bad", [None, "", "junk", pd.NaT])
def test_floor_text_unreadable(bad):
    assert ca.floor_text(bad) == "an unknown time"


def test_stale_reason_names_the_floor_and_the_limit_with_no_dollar_sign():
    floor = pd.Timestamp("2026-12-21 20:22", tz="America/New_York")
    r = ca.stale_reason(floor)
    assert "Mon Dec 21, 8:22 PM ET" in r
    assert f"{ACCOUNT_CASH_STALE_DAYS} days old" in r and "7 days old" in r
    assert "$" not in r
    assert r.startswith("Robinhood's cash figure is SnapTrade's copy from")


# ---------------------------------------------------------------- A4 fences
def _imports(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8-sig"))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            mods.add(base)
            mods.update(f"{base}.{a.name}" for a in n.names)
    return mods


def test_cash_as_of_imports_none_of_the_forbidden_modules():
    mods = _imports(ROOT / "stock_analyzer" / "cash_as_of.py")
    for banned in ("stock_analyzer.broker_connection", "stock_analyzer.margin",
                   "stock_analyzer.db", "streamlit", "requests"):
        assert not any(m == banned or m.startswith(banned + ".") for m in mods), banned


@pytest.mark.parametrize("mod", ["effective_capital", "daily_budget", "broker_frame",
                                 "margin", "leverage_limits", "sync_timing"])
def test_sizing_modules_never_import_the_connection_verdict(mod):
    mods = _imports(ROOT / "stock_analyzer" / f"{mod}.py")
    assert not any("broker_connection" in m for m in mods), mod


def test_cash_as_of_is_a_gate_file():
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    try:
        import pre_tool_checks as p
    finally:
        sys.path.pop(0)
    assert "stock_analyzer/cash_as_of.py" in p._GATE_FILES


def test_stale_days_comes_from_constants_not_a_literal():
    src = (ROOT / "stock_analyzer" / "cash_as_of.py").read_text(encoding="utf-8-sig")
    assert "ACCOUNT_CASH_STALE_DAYS" in src
    assert "SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS" in src


# ---------------------------------------------------------------- C5-2b helpers
import re  # noqa: E402

FLOOR_ISO = "2026-12-22T01:22:00+00:00"      # Mon Dec 21 8:22 PM ET
WHEN = "Mon Dec 21, 8:22 PM ET"
H = f"{SNAPTRADE_HOLDINGS_REFRESH_STALE_HOURS:g}"
_BANNED = (r"\bmay\b", r"\byet\b", r"awareness", r"informational", r"\*\*", r"<")


def _fields(**kw):
    f = {"state": "ok", "cash_check": ca.FLOORED, "cash_floor": FLOOR_ISO,
         "cash_withheld": False, "gap_applied": False, "gap_adjustment": 0.0,
         "gap_tickers": [], "gap_buy_tickers": [], "leverage_gap_buy": None,
         "leverage_gap_tickers": []}
    f.update(kw)
    return f


def _no_banned(text, banned=_BANNED):
    for pat in banned:
        assert not re.search(pat, text, re.I), (pat, text)


# ---------------------------------------------------------------- C1 signature
def test_signature_is_state_and_floor_iso():
    d = ca.decide(_rec(stamp="2026-12-20T01:22:00Z"))
    assert ca.signature(d) == (ca.FLOORED, "2026-12-20T01:22:00+00:00")
    assert ca.signature(ca.decide(_rec(stamp=S.isoformat()))) == (ca.CURRENT, None)
    assert ca.signature(ca.decide(_rec(stamp=None)))[0] == ca.UNREAD
    assert ca.signature(ca.decide(_rec(stamp=None)))[1] is None


@pytest.mark.parametrize("junk", [None, "x", 5, [], {"state": "bogus"}, object()])
def test_signature_never_raises_and_fails_closed(junk):
    assert ca.signature(junk) == (ca.UNREAD, None)


# ---------------------------------------------------------------- C2 as_of_line
def _fmt(x):
    return f"<{x}>"


def test_as_of_line_current_keeps_the_save_date():
    r = _rec(stamp=(S - pd.Timedelta(hours=5)).isoformat())
    assert ca.as_of_line(r, _fmt) == f"Cash as of <{r['updated_at']}>"


def test_as_of_line_floored_states_the_stamp_and_the_save():
    r = _rec(stamp="2026-12-20T01:22:00Z")
    assert ca.as_of_line(r, _fmt) == (
        "Cash as of <2026-12-20T01:22:00+00:00> (SnapTrade's last Robinhood refresh; "
        f"saved <{r['updated_at']}>)")


@pytest.mark.parametrize("rec", [None, {}, "x", {"cash_balance": 1.0, "note": BROKER_CASH_NOTE}])
def test_as_of_line_no_updated_at_is_none(rec):
    assert ca.as_of_line(rec, _fmt) is None


def test_as_of_line_hand_legacy_and_unread_use_the_save_date():
    for r in (_rec(), _rec(stamp=None), _rec(stamp="x", note="Manual")):
        assert ca.as_of_line(r, _fmt) == f"Cash as of <{r['updated_at']}>"


def test_as_of_line_never_raises():
    def boom(_):
        raise RuntimeError("no")
    assert ca.as_of_line(_rec(stamp="2026-12-20T01:22:00Z"), boom) is None
    assert ca.as_of_line(_rec(stamp="2026-12-20T01:22:00Z"), None) is None


# ---------------------------------------------------------------- C3 floor_clause
def test_floor_clause_none_for_everything_that_is_not_a_floor_effect():
    assert ca.floor_clause(None) is None
    assert ca.floor_clause("x") is None
    assert ca.floor_clause({}) is None
    assert ca.floor_clause({"state": "ok"}) is None
    for chk in (ca.NONE, ca.HAND, ca.LEGACY, ca.CURRENT):
        assert ca.floor_clause(_fields(cash_check=chk)) is None, chk
    # floored with an empty gap: nothing was taken off or added
    assert ca.floor_clause(_fields()) is None
    assert ca.floor_clause(_fields(gap_applied=True, gap_adjustment=0.0)) is None
    assert ca.floor_clause(_fields(leverage_gap_buy=0.0)) is None
    # a state that is not a sized state carries no J / B clause
    assert ca.floor_clause(_fields(state="unknown", gap_applied=True, gap_adjustment=-5.0,
                                   gap_buy_tickers=["AAA"])) is None


def test_floor_clause_withheld_unread():
    t = ca.floor_clause(_fields(state="unknown", cash_check=ca.UNREAD, cash_floor=None,
                                cash_withheld=True))
    assert t == ("No new-position sizes today: the broker sync didn't record when Robinhood "
                 "last refreshed the cash figure.")


def test_floor_clause_withheld_stale_floor():
    t = ca.floor_clause(_fields(state="unknown", cash_withheld=True,
                                reason=ca.stale_reason(FLOOR_ISO)))
    assert t == ("No new-position sizes today: Robinhood's cash figure is SnapTrade's copy "
                 f"from {WHEN}, more than 7 days old.")


def test_floor_clause_withheld_floored_states_its_own_reason_not_a_stale_age():
    # daily_budget sets DATE_UNREADABLE_REASON when the save date can't be read: a floored +
    # withheld dict must say that, never "more than 7 days old"
    t = ca.floor_clause(_fields(state="unknown", cash_withheld=True,
                                reason=ca.DATE_UNREADABLE_REASON))
    assert t == f"No new-position sizes today: {ca.DATE_UNREADABLE_REASON}."
    assert "7 days" not in t
    # a trailing period on the reason is not doubled
    t = ca.floor_clause(_fields(state="unknown", cash_withheld=True, reason="x is old."))
    assert t == "No new-position sizes today: x is old."
    # no / empty / non-str reason falls back to the unread reason
    for r in (None, "", "  ", 5):
        t = ca.floor_clause(_fields(state="unknown", cash_withheld=True, reason=r))
        assert t == f"No new-position sizes today: {ca.UNREAD_REASON}."


@pytest.mark.parametrize("names,who,verb", [
    (["BBB"], "BBB's buy", "takes off BBB's buy since then."),
    (["AAA", "BBB"], "", "takes off the buys of AAA and BBB since then."),
    (["AAA", "BBB", "CCC"], "", "takes off the buys of AAA, BBB and CCC since then."),
])
def test_floor_clause_journal_path_one_two_three_names(names, who, verb):
    t = ca.floor_clause(_fields(gap_applied=True, gap_adjustment=-1800.0, gap_buy_tickers=names,
                                gap_tickers=names + ["ZZZ"]))
    assert t == (f"Net capital is $1,800 lower than the cash record: SnapTrade last refreshed "
                 f"Robinhood on {WHEN}, more than {H} hours before this sync, so the app {verb}")


@pytest.mark.parametrize("names,body", [
    (["BBB"], "BBB's $2,000 buy filled after SnapTrade last refreshed Robinhood on {w}, more "
              "than {h} hours before this sync: SnapTrade's positions are short of it, so the "
              "app adds it."),
    (["AAA", "BBB"], "AAA and BBB's $2,000 of buys filled after SnapTrade last refreshed "
                     "Robinhood on {w}, more than {h} hours before this sync: SnapTrade's "
                     "positions are short of them, so the app adds them."),
    (["AAA", "BBB", "CCC"], "AAA, BBB and CCC's $2,000 of buys filled after SnapTrade last "
                            "refreshed Robinhood on {w}, more than {h} hours before this sync: "
                            "SnapTrade's positions are short of them, so the app adds them."),
])
def test_floor_clause_broker_path_one_two_three_names(names, body):
    t = ca.floor_clause(_fields(leverage_gap_buy=2000.0, leverage_gap_tickers=names))
    assert t == "Leverage includes " + body.format(w=WHEN, h=H)


def test_floor_clause_called_state_also_carries_the_clause():
    assert ca.floor_clause(_fields(state="called", leverage_gap_buy=2000.0,
                                   leverage_gap_tickers=["BBB"])) is not None


def test_floor_clause_journal_without_buy_names_says_nothing_never_the_sale_names():
    f = _fields(gap_applied=True, gap_adjustment=-500.0, gap_tickers=["SELLONLY"],
                gap_sell_tickers=["SELLONLY"])
    del f["gap_buy_tickers"]
    assert ca.floor_clause(f) is None


def test_floor_clause_masked_has_no_digit_after_a_dollar_sign():
    for f in (_fields(gap_applied=True, gap_adjustment=-1800.0, gap_buy_tickers=["BBB"]),
              _fields(leverage_gap_buy=2000.0, leverage_gap_tickers=["BBB"])):
        t = ca.floor_clause(f, mask=True)
        assert "••••••" in t and not re.search(r"\$\d", t) and "$" not in t
        assert "$" in ca.floor_clause(f)


def test_floor_clause_texts_have_no_hedge_or_markup_words():
    for f in (_fields(gap_applied=True, gap_adjustment=-1800.0, gap_buy_tickers=["A", "B"]),
              _fields(leverage_gap_buy=2000.0, leverage_gap_tickers=["A"]),
              _fields(state="unknown", cash_check=ca.UNREAD, cash_withheld=True),
              _fields(state="unknown", cash_withheld=True)):
        _no_banned(ca.floor_clause(f))


def test_floor_clause_never_raises():
    class Boom(dict):
        def get(self, *a):
            raise RuntimeError("no")

    assert ca.floor_clause(Boom()) is None
    assert ca.floor_clause(_fields(gap_applied=True, gap_adjustment="x",
                                   gap_buy_tickers=object())) is None


# ---------------------------------------------------------------- C4 gap_sentence
_GAP_HEAD = f"SnapTrade last refreshed Robinhood on {WHEN}, before these trades: for new-position sizes the app counts "


@pytest.mark.parametrize("kw,tail", [
    # a $3,000 buy plus a $3,200 sale: each side states its OWN dollars, nothing is netted
    (dict(buy_tickers=["ANT"], buy_delta=3000.0, sale_tickers=["CRWD"], sale_delta=3200.0),
     "ANT's buy (about $3,000) as already spent and CRWD's sale (about $3,200) as not yet received."),
    # an equal buy and sale: both amounts show (a net would be $0 and print nothing)
    (dict(buy_tickers=["ANT"], buy_delta=1500.0, sale_tickers=["CRWD"], sale_delta=1500.0),
     "ANT's buy (about $1,500) as already spent and CRWD's sale (about $1,500) as not yet received."),
    # several buys
    (dict(buy_tickers=["ANT", "CRWD"], buy_delta=5000.0),
     "the buys of ANT and CRWD (about $5,000) as already spent."),
    (dict(buy_tickers=["A", "B", "C"], buy_delta=900.0),
     "the buys of A, B and C (about $900) as already spent."),
    # one sale only / several sales
    (dict(sale_tickers=["CRWD"], sale_delta=3200.0), "CRWD's sale (about $3,200) as not yet received."),
    (dict(sale_tickers=["A", "B", "C"], sale_delta=70.0),
     "the sales of A, B and C (about $70) as not yet received."),
    # one buy plus several sales: each phrase has its own plural
    (dict(buy_tickers=["ANT"], buy_delta=100.0, sale_tickers=["A", "B"], sale_delta=200.0),
     "ANT's buy (about $100) as already spent and the sales of A and B (about $200) as not yet received."),
    # a ticker in both lists appears in both phrases
    (dict(buy_tickers=["ANT"], buy_delta=100.0, sale_tickers=["ANT"], sale_delta=200.0),
     "ANT's buy (about $100) as already spent and ANT's sale (about $200) as not yet received."),
])
def test_gap_sentence_each_side_states_its_own_dollars(kw, tail):
    assert ca.gap_sentence(FLOOR_ISO, **kw) == _GAP_HEAD + tail


def test_gap_sentence_masked_formatter_is_used_for_each_side():
    got = ca.gap_sentence(FLOOR_ISO, lambda v: "••••••", buy_tickers=["ANT"], buy_delta=3000.0,
                          sale_tickers=["CRWD"], sale_delta=3200.0)
    assert got == _GAP_HEAD + ("ANT's buy (about ••••••) as already spent and CRWD's sale "
                               "(about ••••••) as not yet received.")
    assert not re.search(r"\$\d", got)


def test_gap_sentence_default_formatter_is_a_raw_dollar_figure():
    got = ca.gap_sentence(FLOOR_ISO, buy_tickers=["BBB"], buy_delta=12.0)
    assert "(about $12)" in got


def test_gap_sentence_leaves_out_an_under_a_dollar_or_missing_amount_per_side():
    got = ca.gap_sentence(FLOOR_ISO, buy_tickers=["BBB"], buy_delta=0.4,
                          sale_tickers=["CCC"], sale_delta=250.0)
    assert got == _GAP_HEAD + "BBB's buy as already spent and CCC's sale (about $250) as not yet received."
    got = ca.gap_sentence(FLOOR_ISO, buy_tickers=["BBB"], buy_delta=None)
    assert got == _GAP_HEAD + "BBB's buy as already spent."
    got = ca.gap_sentence(FLOOR_ISO, lambda v: f"${v:,.0f}x", buy_tickers=["BBB"], buy_delta=12.0)
    assert "(about $12x)" in got


@pytest.mark.parametrize("kw", [
    {}, dict(buy_tickers=None, sale_tickers=None), dict(buy_tickers=[], sale_tickers=[]),
    dict(buy_tickers=["", " "], sale_tickers=[" "]), dict(buy_delta=100.0, sale_delta=100.0)])
def test_gap_sentence_no_names_is_none(kw):
    assert ca.gap_sentence(FLOOR_ISO, **kw) is None


def test_gap_sentence_has_no_hedge_or_markup_words():
    # "not yet received" is the sentence's own wording (decision text for a sale), so "yet" is
    # the one word allowed here
    for kw in (dict(buy_tickers=["A"], buy_delta=5.0), dict(sale_tickers=["A"], sale_delta=5.0),
               dict(buy_tickers=["A", "B"], buy_delta=5.0, sale_tickers=["C"], sale_delta=7.0)):
        _no_banned(ca.gap_sentence(FLOOR_ISO, **kw),
                   banned=(r"\bmay\b", r"awareness", r"informational", r"\*\*", r"<"))


def test_gap_sentence_never_raises():
    assert ca.gap_sentence(FLOOR_ISO, buy_tickers=object()) is None
    out = ca.gap_sentence("junk", buy_tickers=["A"], buy_delta="x")
    assert out is None or "an unknown time" in out
    assert ca.gap_sentence(FLOOR_ISO, buy_tickers=["A"], buy_delta=object()) is None

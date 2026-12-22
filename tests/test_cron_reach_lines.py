"""B2-lite C2 (docs/plans/lane-b-design-risk-check.md section 3): what the cron scan lane says
about the names its sector scan did not rank.

Pins `stock_analyzer.cron_reach_lines` (the outage rule, the log line, the email line, the two
fixed lines), the new `render_daily_action_email` kwargs, and the exit_advisor text edit.
The cron wiring itself is pinned in tests/test_one_morning_email_cron.py.
"""
import html as _h
import re

import pandas as pd
import pytest

from stock_analyzer import cron_reach_lines as crl
from stock_analyzer import notify

_TICKERS = [f"T{i}" for i in range(10)]


def _frame(ranked, *, requested_tickers=None, unread=None, download_failed=None,
           requested=None, with_attrs=True):
    df = pd.DataFrame({"Ticker": list(ranked), "Score": [70.0] * len(ranked)})
    if with_attrs:
        rt = list(_TICKERS) if requested_tickers is None else requested_tickers
        df.attrs.update({
            "requested": len(rt) if requested is None else requested,
            "requested_tickers": rt,
            "unread": list(unread or []),
            "unscored": [],
            "stale": [],
        })
        if download_failed is not None:
            df.attrs["download_failed"] = download_failed
    return df


def _reach(df, held=None, universe=None):
    return crl.scan_reach(df, universe_all=list(_TICKERS) if universe is None else universe,
                          held=held)


# ── scan_reach: the outage rule ──────────────────────────────────────────────

def test_exactly_half_unread_is_not_an_outage():
    df = _frame(_TICKERS[5:], unread=_TICKERS[:5])
    r = _reach(df)
    assert r["outage"] is False and r["failure_detail"] is None
    assert (r["unread"], r["requested"]) == (5, 10)
    assert r["n_not_ranked"] == 5 and r["state"] == "some_not_ranked"


def test_more_than_half_unread_is_an_outage_with_the_exact_detail():
    df = _frame(_TICKERS[6:], unread=_TICKERS[:6])
    r = _reach(df)
    assert r["outage"] is True
    assert r["failure_detail"] == (
        "scan_mostly_unread: 6 of 10 sector-scan names couldn't be read (more than 50%) "
        "-- the morning picks were chosen from the rest")


def test_the_failure_detail_names_the_constant_share():
    r = _reach(_frame(_TICKERS[6:], unread=_TICKERS[:6]))
    assert "more than 50%" in r["failure_detail"] and "more than half" not in r["failure_detail"]


def test_requested_none_with_a_requested_tickers_list_uses_its_length():
    df = _frame(_TICKERS[6:], unread=_TICKERS[:6])
    df.attrs["requested"] = None
    r = _reach(df)
    assert r["outage"] is True and (r["unread"], r["requested"]) == (6, 10)
    assert "read record was missing" not in r["log_line"]


def test_download_failed_is_an_outage():
    df = _frame(_TICKERS[1:], unread=[], download_failed=True)
    r = _reach(df)
    assert r["outage"] is True
    assert r["failure_detail"] == "scan_download_failed: the sector scan's price download failed"


def test_the_outage_fraction_is_read_from_the_constant_not_hardcoded(monkeypatch):
    df = _frame(_TICKERS[4:], unread=_TICKERS[:4])          # 4 of 10 unread
    assert _reach(df)["outage"] is False
    monkeypatch.setattr(crl, "SCAN_UNREAD_OUTAGE_FRAC", 0.3)
    r = _reach(df)
    assert r["outage"] is True
    assert r["failure_detail"].startswith("scan_mostly_unread: 4 of 10")


def test_the_constant_is_the_owner_value():
    from stock_analyzer import constants
    assert constants.SCAN_UNREAD_OUTAGE_FRAC == 0.50


def test_a_frame_with_no_attrs_is_never_an_outage_and_the_log_says_it_couldnt_be_checked():
    df = _frame(_TICKERS[:7], with_attrs=False)
    r = _reach(df)
    assert r["outage"] is False and r["failure_detail"] is None
    assert r["unread"] is None and r["requested"] is None
    assert "couldn't be checked" in r["log_line"] and "read record" in r["log_line"]


def test_a_zero_requested_record_is_not_an_outage():
    df = _frame([], requested_tickers=[], requested=0)
    r = _reach(df, universe=[])
    assert r["outage"] is False


# ── scan_reach: the log line and the names ───────────────────────────────────

def test_all_ranked_says_so_and_has_no_email_line():
    df = _frame(_TICKERS)
    r = _reach(df)
    assert r["state"] == "all_ranked" and r["n_not_ranked"] == 0
    assert r["log_line"] == "scan reach: all 10 sector-scan names ranked."
    assert crl.email_line(r, watchlist_ok=True) is None


def test_some_not_ranked_names_every_name_with_its_reason():
    df = _frame(_TICKERS[3:], unread=_TICKERS[:3])
    r = _reach(df)
    assert r["not_ranked"] == [("T0", "couldn't be read"), ("T1", "couldn't be read"),
                               ("T2", "couldn't be read")]
    assert r["log_line"] == (
        "scan reach: 3 of 10 sector-scan names not ranked this run: "
        "T0 (couldn't be read), T1 (couldn't be read), T2 (couldn't be read)")


def test_every_name_is_listed_with_no_cap():
    tk = [f"N{i}" for i in range(40)]
    df = _frame(tk[30:], requested_tickers=tk, unread=tk[:30])
    r = _reach(df, universe=tk)
    assert r["n_not_ranked"] == 30
    assert all(f"N{i} (" in r["log_line"] for i in range(30))


def test_held_names_are_excluded_on_the_grow_surface():
    df = _frame(_TICKERS[2:], unread=_TICKERS[:2])
    r = _reach(df, held=["T0"])
    assert [t for t, _ in r["not_ranked"]] == ["T1"]
    assert r["n_expected"] == 9


def test_a_dollar_sign_is_unescaped_in_the_log_line_and_the_names():
    tk = ["AB$C"] + [f"X{i}" for i in range(9)]
    df = _frame(tk[1:], requested_tickers=tk, unread=["AB$C"])
    r = _reach(df, universe=tk)
    assert r["not_ranked"][0][0] == "AB$C"
    assert "AB$C (couldn't be read)" in r["log_line"] and "\\$" not in r["log_line"]


def test_no_scan_state_log_line():
    r = crl.scan_reach(pd.DataFrame(), universe_all=[], held=None)
    assert r["state"] == "no_scan" and r["outage"] is False
    assert r["log_line"] == ("scan reach: couldn't tell which names were ranked "
                             "(no read record / nothing expected).")
    assert crl.email_line(r, watchlist_ok=True) is None


@pytest.mark.parametrize("bad", [None, "garbage", 5, {}, [], pd.DataFrame({"x": [1]})])
def test_garbage_input_gives_a_safe_dict_and_never_raises(bad):
    r = crl.scan_reach(bad, universe_all=None, held=object())
    assert isinstance(r, dict) and r["outage"] is False
    for k in ("state", "n_expected", "n_not_ranked", "not_ranked", "outage", "unread",
              "requested", "log_line", "failure_detail"):
        assert k in r
    assert isinstance(r["log_line"], str)
    assert crl.email_line(r, watchlist_ok=False) is None


# ── email_line ───────────────────────────────────────────────────────────────

def test_email_line_count_text_and_the_watchlist_clause_only_when_ok():
    r = _reach(_frame(_TICKERS[3:], unread=_TICKERS[:3]))
    base = "3 of 10 scan names weren't ranked this run, so none of them is a scan pick in this email."
    assert crl.email_line(r, watchlist_ok=False) == base
    assert crl.email_line(r, watchlist_ok=True) == (
        base + " 📋 Watchlist names are checked on their own.")


def test_email_line_wording_says_in_this_email_and_never_points_below():
    r = _reach(_frame(_TICKERS[3:], unread=_TICKERS[:3]))
    plain = crl.email_line(r, watchlist_ok=False)
    with_wl = crl.email_line(r, watchlist_ok=True)
    assert plain.endswith("scan pick in this email.") and "today" not in plain
    assert "below" not in with_wl and with_wl.endswith("checked on their own.")


@pytest.mark.parametrize("bad", [None, {}, 0, "x", {"state": "some_not_ranked"},
                                 {"state": "all_ranked", "n_not_ranked": 0, "n_expected": 4},
                                 {"state": "no_scan", "n_not_ranked": 2, "n_expected": 4}])
def test_email_line_is_none_for_falsy_all_ranked_and_no_scan(bad):
    assert crl.email_line(bad, watchlist_ok=True) is None


def test_the_two_fixed_lines():
    assert crl.MOVERS_LINE == "Breakout movers are decided on 🏠 Grow Today only."
    assert crl.LEADING_LIFT_LOG == (
        "scan: picks ranked without the leading-sector lift that 🏠 Grow Today adds "
        "(CronLeadingSectorsEmpty; disclose-only until the ~2027-01-15 re-run).")


# ── notify.render_daily_action_email ─────────────────────────────────────────

_REACH = "3 of 10 scan names weren't ranked this run, so none of them is a scan pick in this email."
_PICK = {"ticker": "AAA", "composite_score": 80.0, "score": 70.0, "sector": "Tech",
         "thesis": "t", "sizing": {"entry_lo": 99.0, "entry_hi": 101.0, "shares": 10,
                                   "total_cost": 1000.0, "stop": 94.0, "port_pct": 7.1}}


def _render(**kw):
    return notify.render_daily_action_email(
        top_pick=dict(_PICK), exit_alerts=[], other_picks=[], built_at="2026-10-16T09:45:00",
        **kw)


def test_render_with_both_lines_none_is_byte_identical_to_omitting_them():
    assert _render() == _render(scan_reach_line=None, movers_line=None)


def test_render_shows_the_escaped_lines_in_the_html_and_never_in_the_subject():
    s0, h0 = _render()
    subject, html = _render(scan_reach_line="3 of 10 <b>x</b> & more", movers_line=crl.MOVERS_LINE)
    assert "3 of 10 &lt;b&gt;x&lt;/b&gt; &amp; more" in html and "<b>x</b>" not in html
    assert crl.MOVERS_LINE in html
    assert subject == s0 and "scan names" not in subject and "Breakout" not in subject


def test_render_lines_are_the_only_difference_and_sit_below_the_pick():
    _s0, h0 = _render()
    _s, html = _render(scan_reach_line=_REACH, movers_line=crl.MOVERS_LINE)
    blocks = re.findall(r"<div[^>]*>[^<]*(?:%s|%s)[^<]*</div>" % (
        re.escape(_h.escape(_REACH)), re.escape(crl.MOVERS_LINE)), html)
    assert len(blocks) == 2
    stripped = html
    for b in blocks:
        stripped = stripped.replace(b, "")
    assert stripped == h0
    assert html.index("TOP SCAN PICK") < html.index(_h.escape(_REACH))
    at = html.index(_h.escape(_REACH))
    assert "border-left" not in html[at - 200:at]          # a plain muted line, not a box


def test_render_each_line_alone():
    _s, h1 = _render(scan_reach_line=_REACH)
    _s, h2 = _render(movers_line=crl.MOVERS_LINE)
    assert _h.escape(_REACH) in h1 and crl.MOVERS_LINE not in h1
    assert crl.MOVERS_LINE in h2 and _h.escape(_REACH) not in h2


# ── exit_advisor: the deterioration caption ends on the decision, no disclaimer ──

def test_candidate_caption_ends_on_the_verdict_and_has_no_disclaimer():
    from stock_analyzer import exit_advisor as ea
    flag = {"tier": ea.TRIM, "dd_from_peak_pct": 17.6, "trend_ma": 50}
    for phrase in ("a buy", "ENTER NOW"):
        cap = ea.candidate_deterioration_caption(flag, "XYZ", verdict_phrase=phrase)
        assert cap.endswith(f"the composite still rates it {phrase}.")
        assert "Awareness only" not in cap and "eyes open" not in cap


# ── universe_tickers: the payload's keys are bucket labels, not tickers ──────

def test_universe_tickers_flattens_the_payload_values_not_the_bucket_labels():
    assert crl.universe_tickers({"Tech": ["AAA", "BBB"], "Energy": ["BBB", "CCC"]}) == [
        "AAA", "BBB", "CCC"]


@pytest.mark.parametrize("bad", [None, "x", 5, [], {"Tech": None}, {"Tech": "AAA"}])
def test_universe_tickers_is_safe_on_garbage(bad):
    assert crl.universe_tickers(bad) == []

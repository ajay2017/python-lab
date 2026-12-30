"""ExitSignalFlicker C1 (docs/plans/exit-signal-flicker.md, pre-registered 2026-12-16):
`stock_analyzer/exit_flicker_readout.py`, the pure readout. Synthetic frames and journals only;
no DB, no network. The pre-registered values are pinned literally.
"""
import ast
import pathlib
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stock_analyzer import constants as C
from stock_analyzer import exit_advisor
from stock_analyzer import exit_flicker_readout as x
from stock_analyzer.data import is_trading_day

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SRC = _ROOT / "stock_analyzer" / "exit_flicker_readout.py"


# ── builders ─────────────────────────────────────────────────────────────────

def sessions(end, n):
    """The `n` NYSE sessions ending on `end` (oldest first)."""
    out, d = [], end
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def raw_frame(ss, close, adj=None, splits=None, open_=None):
    close = np.asarray(close, float)
    adj = close if adj is None else np.asarray(adj, float)
    sp = np.zeros(len(ss)) if splits is None else np.asarray(splits, float)
    op = close if open_ is None else np.asarray(open_, float)
    return pd.DataFrame({"Open": op, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                         "Adj Close": adj, "Volume": 1e6, "Stock Splits": sp},
                        index=pd.DatetimeIndex([pd.Timestamp(s) for s in ss]))


def trades(*rows):
    """rows: (id, ticker, action, shares, price, traded_at)."""
    return pd.DataFrame([{"id": i, "ticker": t, "action": a, "shares": sh, "price": p,
                          "traded_at": ts, "asset_type": "stock"} for i, t, a, sh, p, ts in rows])


_END = date(2026, 12, 10)
_SS = sessions(_END, 200)
# rising 192 bars, then a crash: EXIT from 2026-12-02 on (price < avg cost and deep drawdown)
_CRASH = np.array([100 + 0.1 * i for i in range(190)] + [120, 118, 110, 100, 90, 85, 82, 80, 79, 78],
                  float)
_FLAT = raw_frame(_SS, np.full(200, 500.0))
_BUY = (1, "AAA", "BUY", 10, 100.0, "2026-11-20T15:00:00Z")


def _crash_replay(*rows, checkpoint=_END, raw=None):
    j, _ = x.prepare_trades(trades(*(rows or (_BUY,))))
    return x.replay_close_tiers(j, "AAA", raw if raw is not None else raw_frame(_SS, _CRASH),
                                _FLAT, checkpoint=checkpoint)


def entry(tier, held=True, shares=10.0, price=100.0):
    return {"tier": tier, "held": held, "shares": shares, "price": price}


_E, _N, _U = x.EXIT, x.NO_TIER, x.UNREAD
_BASE = sessions(date(2026, 10, 30), 60)     # the sessions the synthetic replays sit on


def rep(tiers, start=0):
    """A replay dict over consecutive sessions from _BASE[start]; None skips (absent)."""
    return {_BASE[start + i]: entry(t) for i, t in enumerate(tiers) if t is not None}


# ── pins ─────────────────────────────────────────────────────────────────────

def test_pre_registered_constants_are_pinned_literally():
    assert C.EXIT_FLICKER_READ_MARGIN_PP == 1.0
    assert C.EXIT_FLICKER_READ_HORIZON == 10
    assert C.EXIT_FLICKER_READ_CONFIRM_HORIZON == 20
    assert C.EXIT_FLICKER_REPLAY_MIN_AGREEMENT == 0.80
    assert C.EXIT_FLICKER_REPLAY_MIN_EXIT_DAYS == 10
    # the floors are REUSED from the gate ledger, never duplicated
    assert (C.GATE_LEDGER_FIRM_CALLS, C.GATE_LEDGER_MIN_CALLS, C.GATE_LEDGER_MIN_TICKERS) == (15, 8, 5)
    assert x.GATE_LEDGER_FIRM_CALLS is C.GATE_LEDGER_FIRM_CALLS
    assert x.GATE_LEDGER_MIN_CALLS is C.GATE_LEDGER_MIN_CALLS
    assert x.GATE_LEDGER_MIN_TICKERS is C.GATE_LEDGER_MIN_TICKERS
    assert not hasattr(C, "EXIT_FLICKER_READ_FIRM_CALLS")


def test_module_pre_registration_values_are_pinned():
    assert x.QUIET_LOOKBACK_SESSIONS == 5 and x.PRICE_TOLERANCE == 0.005
    assert x.BETA_WINDOW_RETURNS == 120 and x.BETA_MIN_VALID_RETURNS == 60
    assert x.WINDOW_START == date(2026, 7, 21)
    assert x.EXIT_SIGNALS_TRUSTED_FROM == date(2026, 11, 1)
    assert x.HORIZONS == (5, 10, 20)
    assert x.COUNTED_READS == (date(2027, 1, 12), date(2027, 2, 15), date(2027, 3, 31),
                               date(2027, 6, 30))
    assert x.SUNSET_READ == date(2027, 6, 30)
    assert x.EXIT == "EXIT"


def test_module_is_pure_no_streamlit_no_db_write_no_clock():
    tree = ast.parse(_SRC.read_text(encoding="utf-8"))
    imported = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            imported += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            imported.append(n.module or "")
            imported += [f"{n.module}.{a.name}" for a in n.names]
    assert not any("streamlit" in m for m in imported)
    db_attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                and isinstance(n.value, ast.Name) and n.value.id == "db"}
    assert db_attrs == {"recalculate_from_trades"}          # the one pure replay; no write
    src = _SRC.read_text(encoding="utf-8")
    assert not any(m.split(".")[0] in ("yfinance", "requests", "httpx", "supabase") for m in imported)
    for banned in ("date.today", "utcnow", "datetime.now"):
        assert banned not in src


# ── calendar ─────────────────────────────────────────────────────────────────

def test_session_calendar_friday_christmas_and_half_days():
    assert x.next_session(date(2026, 12, 4)) == date(2026, 12, 7)          # Fri -> Mon
    assert x.next_session(date(2026, 12, 24)) == date(2026, 12, 28)        # half day -> past Christmas (12-26 is a Saturday)
    assert x.next_session(date(2026, 11, 25)) == date(2026, 11, 27)        # Thanksgiving skipped
    assert is_trading_day(date(2026, 11, 27)) and is_trading_day(date(2026, 12, 24))   # half days
    assert x.session_add(date(2026, 12, 4), 0) == date(2026, 12, 4)
    assert x.session_add(date(2026, 12, 4), 2) == date(2026, 12, 8)


def test_foreign_suffix_excluded_share_classes_kept():
    assert x.is_foreign("RY.TO") and x.is_foreign("vod.l") and x.is_foreign("ABC.NS")
    assert not x.is_foreign("BRK.B") and not x.is_foreign("BF.A") and not x.is_foreign("AAPL")


# ── prices as Yahoo served them AT t ─────────────────────────────────────────

def test_asof_frame_dividend_adjusts_only_earlier_bars():
    ss = sessions(date(2026, 12, 10), 40)
    adj = np.array([98.0] * 20 + [100.0] * 20)               # a 2% dividend, ex-date = bar 20
    f = x.asof_frame(raw_frame(ss, np.full(40, 100.0), adj=adj), ss[-1])
    assert f["Close"].iloc[0] == pytest.approx(98.0) and f["Close"].iloc[-1] == pytest.approx(100.0)
    # a dividend AFTER t leaves every bar up to t as the raw close (d(s) / d(t) = 1)
    g = x.asof_frame(raw_frame(ss, np.full(40, 100.0), adj=adj), ss[10])
    assert g["Close"].tolist() == pytest.approx([100.0] * 11)


def test_asof_frame_unreads_without_a_clean_bar_on_t_and_never_fills():
    ss = sessions(date(2026, 12, 10), 40)
    close = np.full(40, 100.0)
    close[-1] = np.nan
    assert x.asof_frame(raw_frame(ss, close), ss[-1]) is None            # NaN close on t
    assert x.asof_frame(raw_frame(ss[:-1], close[:-1]), ss[-1]) is None  # no bar dated t
    assert x.asof_frame(None, ss[-1]) is None
    bad_adj = raw_frame(ss, np.full(40, 100.0), adj=np.where(np.arange(40) == 39, np.nan, 100.0))
    assert x.asof_frame(bad_adj, ss[-1]) is None                          # d(t) not clean


def test_asof_frame_ends_on_t_and_is_the_six_month_slice():
    ss = sessions(date(2026, 12, 10), 200)
    f = x.asof_frame(raw_frame(ss, np.full(200, 100.0)), ss[-1])
    assert f.index[-1] == pd.Timestamp(ss[-1])
    read_day = x.next_session(ss[-1])
    assert f.index[0] >= pd.Timestamp(read_day) - pd.DateOffset(months=6)
    assert 118 <= len(f) <= 131                                            # ~6 months of sessions
    g = x.asof_frame(raw_frame(ss, np.full(200, 100.0)), ss[150])
    assert g.index[-1] == pd.Timestamp(ss[150])                            # no bar after t


def test_slice_starts_at_the_read_day_minus_six_months_boundary_bar():
    ss = sessions(date(2026, 12, 10), 200)
    t = date(2026, 12, 4)                                  # a Friday: the read day is Monday 12-07
    start = pd.Timestamp(date(2026, 12, 7)) - pd.DateOffset(months=6)          # 2026-06-07 (a Sunday)
    f = x.asof_frame(raw_frame(ss, np.full(200, 100.0)), t)
    assert f.index[0] == pd.Timestamp(x.next_session(date(2026, 6, 6)))        # first session on/after the start
    assert pd.Timestamp(x.previous_trading_day(f.index[0].date())) < start <= f.index[0]
    # t - 6 months (2026-06-04, a session) would have been one bar earlier than the read-day slice
    assert pd.Timestamp(date(2026, 6, 4)) not in f.index


def test_split_after_t_leaves_price_above_cost_and_no_exit_but_a_naive_replay_would():
    ss = sessions(_END, 200)
    true = np.array([100 + 0.15 * i for i in range(192)] + [125, 121, 118, 116, 115, 115, 115, 115],
                    float)
    split_ix = 198
    served = np.where(np.arange(200) >= split_ix, true / 2, true * 0.5)   # today's split-adjusted
    sp = np.zeros(200)
    sp[split_ix] = 2.0
    raw = raw_frame(ss, served, splits=sp)
    t = ss[197]                                                             # the session before the split
    j, _ = x.prepare_trades(trades((1, "AAA", "BUY", 10, 105.0, "2026-11-02T15:00:00Z")))
    good = x.replay_close_tiers(j, "AAA", raw, raw_frame(ss, np.full(200, 500.0)), checkpoint=t)
    assert good[t]["price"] == pytest.approx(115.0)                         # pre-split dollars, as served on t
    assert good[t]["price"] >= 105.0 and good[t]["tier"] != x.EXIT
    naive = raw.copy()
    naive["Stock Splits"] = 0.0                                             # the correction removed
    bad = x.replay_close_tiers(j, "AAA", naive, raw_frame(ss, np.full(200, 500.0)), checkpoint=t)
    assert bad[t]["price"] < 105.0 and bad[t]["tier"] == x.EXIT             # the correction bites


def test_adjusted_prices_use_adj_close_and_open_times_the_dividend_factor():
    ss = sessions(date(2026, 12, 10), 5)
    raw = raw_frame(ss, [100, 100, 100, 100, 100], adj=[98, 98, 98, 100, 100], open_=[101, 101, 101, 101, 101])
    px = x.adjusted_prices(raw, ss[-1])
    assert px[ss[0]]["close"] == pytest.approx(98.0) and px[ss[0]]["open"] == pytest.approx(101 * 0.98)
    assert px[ss[-1]]["open"] == pytest.approx(101.0)
    assert ss[-1] not in x.adjusted_prices(raw, ss[-2])                     # as-of cut
    raw.loc[pd.Timestamp(ss[2]), "Close"] = np.nan
    assert ss[2] not in x.adjusted_prices(raw, ss[-1])                      # NaN -> unpriced, not filled


# ── the replay ───────────────────────────────────────────────────────────────

def test_replay_parity_with_a_direct_assess_holding_call():
    r = _crash_replay()
    assert r[date(2026, 12, 1)]["tier"] != x.EXIT and r[date(2026, 12, 2)]["tier"] == x.EXIT
    from stock_analyzer import risk, technicals
    from stock_analyzer.tax_advisor import _build_open_lots
    j, _ = x.prepare_trades(trades(_BUY))
    for t in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 10)):
        raw = raw_frame(_SS, _CRASH)
        frame = raw[raw.index <= pd.Timestamp(t)]
        df = technicals.compute_indicators(frame)
        lots = _build_open_lots("AAA", j[j["_day"] <= t], x.next_session(t))
        payload = exit_advisor.assess_holding(
            "AAA", df, _FLAT[_FLAT.index <= pd.Timestamp(t)], price=float(df["Close"].iloc[-1]),
            atr=risk.atr_stop_loss(df, multiplier=C.ATR_STOP_MULT)[1], avg_cost=100.0, shares=10.0,
            age_days=max(l["days_held"] for l in lots),
            peak_window_days=exit_advisor.material_add_window_days(lots),
            peak_since=exit_advisor.peak_since_date(lots))
        assert r[t]["tier"] == (payload["tier"] if payload else x.NO_TIER)


def test_replay_has_no_look_ahead_and_stops_at_the_checkpoint():
    full = _crash_replay()
    cut = _crash_replay(checkpoint=date(2026, 12, 2))
    assert max(cut) == date(2026, 12, 2) and cut[date(2026, 12, 2)]["tier"] == full[date(2026, 12, 2)]["tier"]
    wild = _CRASH.copy()
    wild[-5:] = 1e6                                   # bars after 2026-12-02 rewritten (dividend-free)
    assert _crash_replay(checkpoint=date(2026, 12, 2), raw=raw_frame(_SS, wild))[date(2026, 12, 2)] \
        == cut[date(2026, 12, 2)]


def test_replay_lots_today_is_the_read_day_not_t(monkeypatch):
    seen = []
    real = exit_advisor.assess_holding

    def spy(*a, **k):
        seen.append(k.get("age_days"))
        return real(*a, **k)
    monkeypatch.setattr(x.exit_advisor, "assess_holding", spy)
    # bought Thursday 2026-11-19, read for Friday 2026-11-20's close on Monday 2026-11-23: 4 days
    j, _ = x.prepare_trades(trades((1, "AAA", "BUY", 10, 100.0, "2026-11-19T15:00:00Z")))
    x.replay_close_tiers(j, "AAA", raw_frame(_SS, _CRASH), _FLAT, checkpoint=date(2026, 11, 20))
    # Thu 11-19 is read on Fri 11-20 (1 day old); Fri 11-20 is read on Monday 11-23 (4 days old, not 1)
    assert seen == [1, 4]


def test_unread_session_is_never_clear():
    ss, close = list(_SS), _CRASH.copy()
    close[-3] = np.nan                                              # 2026-12-08 has no clean close
    r = _crash_replay(raw=raw_frame(ss, close))
    assert r[date(2026, 12, 8)]["tier"] == x.UNREAD
    r2 = x.replay_close_tiers(x.prepare_trades(trades(_BUY))[0], "AAA", raw_frame(_SS, _CRASH),
                              raw_frame(_SS[:-3], np.full(197, 500.0)), checkpoint=_END)
    assert r2[date(2026, 12, 8)]["tier"] == x.UNREAD                # SPY unread -> unread


def test_held_gating_full_sale_on_s1_gives_no_episode_sale_on_a_gives_frozen_continuation():
    sale_on_s1 = _crash_replay(_BUY, (2, "AAA", "SELL", 10, 95.0, "2026-12-02T15:00:00Z"))
    assert not sale_on_s1[date(2026, 12, 2)]["held"] and sale_on_s1[date(2026, 12, 2)]["tier"] == x.EXIT
    assert x.build_episodes({"AAA": sale_on_s1}, checkpoint=_END) == []
    sale_on_a = _crash_replay(_BUY, (2, "AAA", "SELL", 10, 95.0, "2026-12-03T15:00:00Z"))
    eps = x.build_episodes({"AAA": sale_on_a}, checkpoint=_END)
    assert [(e["s1"], e["a"]) for e in eps] == [(date(2026, 12, 2), date(2026, 12, 3))]
    assert not sale_on_a[date(2026, 12, 4)]["held"] and sale_on_a[date(2026, 12, 4)]["tier"] == x.EXIT
    assert sale_on_a[date(2026, 12, 4)]["shares"] == 10.0          # frozen position


def test_partial_sale_is_not_frozen_and_a_rebuy_inside_the_window_does_not_end_the_freeze(monkeypatch):
    part = _crash_replay(_BUY, (2, "AAA", "SELL", 4, 95.0, "2026-12-03T15:00:00Z"))
    assert part[date(2026, 12, 4)]["held"] and part[date(2026, 12, 4)]["shares"] == 6.0   # a partial sale: not frozen
    seen = {}
    real = exit_advisor.assess_holding

    def spy(*a, **k):
        seen[k["peak_since"]] = k["shares"]
        return real(*a, **k)
    monkeypatch.setattr(x.exit_advisor, "assess_holding", spy)
    # full sale on A (12-03), re-buy on A+3 (12-08): R keeps reading the FROZEN position (10 shares from
    # the original lot, peak_since = its buy date); `held` follows the journal
    rebuy = _crash_replay(_BUY, (2, "AAA", "SELL", 10, 95.0, "2026-12-03T15:00:00Z"),
                          (3, "AAA", "BUY", 5, 85.0, "2026-12-08T15:00:00Z"))
    assert not rebuy[date(2026, 12, 7)]["held"] and rebuy[date(2026, 12, 7)]["shares"] == 10.0
    assert rebuy[date(2026, 12, 8)]["held"] is True
    assert rebuy[date(2026, 12, 8)]["shares"] == 10.0                      # not the journal's 5
    assert seen == {date(2026, 11, 20): 10.0}                              # never the re-buy's lot / peak_since
    # the journal resumes once the window ends
    long = _crash_replay((1, "AAA", "BUY", 10, 100.0, "2026-09-01T15:00:00Z"),
                         (2, "AAA", "SELL", 10, 95.0, "2026-09-15T15:00:00Z"),
                         (3, "AAA", "BUY", 5, 85.0, "2026-09-22T15:00:00Z"))
    frozen_end = x.session_add(date(2026, 9, 15), x.FREEZE_SESSIONS)
    assert long[frozen_end]["shares"] == 10.0 and long[frozen_end]["held"]
    after = x.next_session(frozen_end)
    assert long[after]["shares"] == 5.0 and long[after]["held"]


def test_replay_rows_carry_frozen_flag():
    r = _crash_replay(_BUY, (2, "AAA", "SELL", 10, 95.0, "2026-12-03T15:00:00Z"),
                      (3, "AAA", "BUY", 5, 85.0, "2026-12-08T15:00:00Z"))
    assert all(e["frozen"] is False for t, e in r.items() if t < date(2026, 12, 3))
    assert all(e["frozen"] is True for t, e in r.items() if t >= date(2026, 12, 3))
    assert r[date(2026, 12, 8)]["held"] is True and r[date(2026, 12, 8)]["frozen"] is True
    assert all(e["frozen"] is False for e in _crash_replay().values())


def _spy_read_tier(monkeypatch):
    seen = {}
    real = x._read_tier

    def spy(ticker, t, raw, spy_raw, **k):
        seen[t] = (k["shares"], exit_advisor.peak_since_date(k["lots"]))
        return real(ticker, t, raw, spy_raw, **k)
    monkeypatch.setattr(x, "_read_tier", spy)
    return seen


_SALE_REBUY = ((1, "AAA", "BUY", 10, 100.0, "2026-09-01T15:00:00Z"),
               (2, "AAA", "SELL", 10, 95.0, "2026-09-15T15:00:00Z"),
               (3, "AAA", "BUY", 5, 85.0, "2026-09-22T15:00:00Z"))


def test_sale_of_a_rebuy_exactly_at_window_expiry_freezes_the_rebought_position(monkeypatch):
    seen = _spy_read_tier(monkeypatch)
    e = x.session_add(date(2026, 9, 15), x.FREEZE_SESSIONS + 1)
    r = _crash_replay(*_SALE_REBUY, (4, "AAA", "SELL", 5, 80.0, f"{e}T15:00:00Z"))
    assert r[e]["held"] is False and r[e]["frozen"] is True and r[e]["shares"] == 5.0
    assert seen[e] == (5.0, date(2026, 9, 22))                    # the re-bought lot, not the pre-sale one
    before = x.session_add(date(2026, 9, 15), x.FREEZE_SESSIONS)
    assert r[before]["shares"] == 10.0 and r[before]["frozen"] is True   # the ORIGINAL frozen position


def test_sale_of_a_rebuy_inside_the_window_starts_no_new_freeze():
    # a named residual, pinned as current behaviour: a sale inside the window starts no second freeze
    last_frozen = x.session_add(date(2026, 9, 15), x.FREEZE_SESSIONS)
    r = _crash_replay(*_SALE_REBUY, (4, "AAA", "SELL", 5, 80.0, f"{last_frozen}T15:00:00Z"))
    assert last_frozen in r and r[last_frozen]["frozen"] is True
    assert x.session_add(date(2026, 9, 15), x.FREEZE_SESSIONS + 1) not in r


def test_freeze_lasts_a_bounded_number_of_sessions():
    r = _crash_replay((1, "AAA", "BUY", 10, 100.0, "2026-09-01T15:00:00Z"),
                      (2, "AAA", "SELL", 10, 95.0, "2026-09-15T15:00:00Z"))   # sold long before the checkpoint
    frozen = [t for t, e in r.items() if not e["held"]]
    assert len(frozen) == x.FREEZE_SESSIONS + 1 and frozen[0] == date(2026, 9, 15)
    assert x.session_add(frozen[0], x.FREEZE_SESSIONS) == frozen[-1] and x.next_session(frozen[-1]) not in r


def test_trade_day_time_context_late_logged_and_utc_midnight_rows():
    j, _ = x.prepare_trades(trades(
        (1, "AAA", "BUY", 10, 100.0, "2026-12-11T00:30:00Z"),     # 19:30 ET on 12-10, UTC date 12-11
        (2, "AAA", "BUY", 5, 100.0, "2026-12-10T21:00:00Z")))     # 16:00 ET import anchor, 12-10
    assert sorted(j["_day"]) == [date(2026, 12, 10), date(2026, 12, 10)]
    # a BUY logged a day late (dated after t) is not in the position at t
    late_buy = _crash_replay((1, "AAA", "BUY", 10, 100.0, "2026-12-03T15:00:00Z"))
    assert date(2026, 12, 2) not in late_buy and late_buy[date(2026, 12, 3)]["held"]
    # a SELL logged a day late (dated after t) does not reduce the position at t
    late_sell = _crash_replay(_BUY, (2, "AAA", "SELL", 10, 95.0, "2026-12-03T15:00:00Z"))
    assert late_sell[date(2026, 12, 2)]["held"] and late_sell[date(2026, 12, 2)]["shares"] == 10.0


def test_prepare_trades_as_of_cut_and_unparseable():
    j, c = x.prepare_trades(trades(_BUY, (2, "AAA", "SELL", 10, 95.0, "2026-12-03T15:00:00Z"),
                                   (3, "AAA", "BUY", 1, 1.0, "not a time")), as_of=date(2026, 12, 2))
    assert len(j) == 1 and c == {"unparseable": 1, "after_as_of": 1}


# ── episodes ─────────────────────────────────────────────────────────────────

def _frozen_s1(frozen, held=True):
    r = rep([_N] * 5 + [_E, _N, _N])
    r[_BASE[5]] = {**entry(_E, held=held), "frozen": frozen}
    return {"T": r}


def test_s1_on_a_frozen_and_held_session_starts_no_episode_and_is_counted():
    skipped = {}
    eps = x.build_episodes(_frozen_s1(True), checkpoint=_BASE[-1], since=_BASE[0], skipped=skipped)
    assert eps == [] and skipped == {"frozen_held_s1": 1}
    # the same row with frozen False is an episode and nothing is skipped
    skipped = {}
    eps = x.build_episodes(_frozen_s1(False), checkpoint=_BASE[-1], since=_BASE[0], skipped=skipped)
    assert len(eps) == 1 and not skipped.get("frozen_held_s1")
    # frozen and NOT held: the existing held rule drops it, and it is not counted
    skipped = {}
    assert x.build_episodes(_frozen_s1(True, held=False), checkpoint=_BASE[-1], since=_BASE[0],
                            skipped=skipped) == []
    assert not skipped.get("frozen_held_s1")
    # no `skipped` argument still works
    assert x.build_episodes(_frozen_s1(True), checkpoint=_BASE[-1], since=_BASE[0]) == []


def test_a_frozen_exit_read_still_blocks_a_later_s1_through_the_lookback():
    r = rep([_N] * 5 + [_E, _N, _N, _N, _N, _E])
    r[_BASE[5]] = {**entry(_E), "frozen": True}
    skipped = {}
    eps = x.build_episodes({"T": r}, checkpoint=_BASE[-1], since=_BASE[0], skipped=skipped)
    assert eps == [] and skipped == {"frozen_held_s1": 1}       # S1 at index 10 is blocked by the frozen EXIT at 5 (S1-5)


def test_quiet_lookback_five_blocks_six_does_not():
    blocked = x.build_episodes({"T": rep([_E] + [_N] * 4 + [_E, _N, _N])}, checkpoint=_BASE[-1], since=_BASE[0])
    assert [e["s1"] for e in blocked] == [_BASE[0]]                       # EXIT at S1-5 blocks
    open_ = x.build_episodes({"T": rep([_E] + [_N] * 5 + [_E, _N, _N])}, checkpoint=_BASE[-1], since=_BASE[0])
    assert [e["s1"] for e in open_] == [_BASE[0], _BASE[6]]               # S1-6 is outside the lookback


def test_run_length_one_vs_two_and_group():
    one = x.build_episodes({"T": rep([_E, _N, _N])}, checkpoint=_BASE[-1], since=_BASE[0])[0]
    two = x.build_episodes({"T": rep([_E, _E, _N])}, checkpoint=_BASE[-1], since=_BASE[0])[0]
    assert one["run_length"] == 1 and one["one_day"] is True and one["a"] == _BASE[1]
    assert two["run_length"] == 2 and two["one_day"] is False
    assert x.build_episodes({"T": rep([_E, _E, _E, _N])}, checkpoint=_BASE[-1], since=_BASE[0])[0]["run_length"] == 3
    assert len(x.build_episodes({"T": rep([_E, _E, _E, _N])}, checkpoint=_BASE[-1], since=_BASE[0])) == 1
    assert x.run_length_buckets([{"run_length": n} for n in (1, 1, 2, 3, 5, 6, 9)]) == \
        {"1": 2, "2": 1, "3-5": 2, ">5": 2}


def test_episode_window_checkpoint_and_one_day_unknown_past_checkpoint():
    r = rep([_N, _E, _N])
    assert x.build_episodes({"T": r}, checkpoint=_BASE[-1], since=_BASE[2]) == []          # before the window
    assert x.build_episodes({"T": r}, checkpoint=_BASE[0]) == []                           # after the checkpoint
    at_edge = x.build_episodes({"T": r}, checkpoint=_BASE[1], since=_BASE[0])[0]
    assert at_edge["one_day"] is None                                                       # R(A) not read


def test_unread_in_lookback_neither_blocks_nor_starts_but_is_flagged():
    eps = x.build_episodes({"T": rep([_U, _N, _N, _N, _N, _E, _N])}, checkpoint=_BASE[-1], since=_BASE[0])
    assert len(eps) == 1 and eps[0]["lookback_unread"] is True
    assert x.build_episodes({"T": rep([_U, _N])}, checkpoint=_BASE[-1], since=_BASE[0]) == []   # UNREAD never starts


def test_not_held_exit_never_starts_an_episode():
    r = rep([_E, _N])
    r[_BASE[0]]["held"] = False
    assert x.build_episodes({"T": r}, checkpoint=_BASE[-1], since=_BASE[0]) == []


# ── WAIT ─────────────────────────────────────────────────────────────────────

def _ep(tiers):
    r = rep(tiers + [_N] * 30)
    return x.build_episodes({"T": r}, checkpoint=_BASE[-1], since=_BASE[0])[0], r


def test_wait_holds_to_the_close_for_e_dash_e_and_sells_at_t_star_plus_one_for_e_dash_e_e():
    ep, r = _ep([_E, _N, _E, _N])                         # E,-,E: no two EXITs in a row
    w = x.wait_outcome(ep, r, 10)
    assert w["t_star"] is None and w["sale_kind"] == "close" and w["sale_session"] == x.session_add(ep["a"], 10)
    ep, r = _ep([_E, _N, _E, _E, _N])                     # E,-,E,E: t* = A+2
    w = x.wait_outcome(ep, r, 10)
    assert w["t_star"] == x.session_add(ep["a"], 2) and w["sale_kind"] == "open"
    assert w["sale_session"] == x.session_add(ep["a"], 3)
    assert w["censored"] is False and w["end"] == w["t_star"]


def test_multi_day_episode_waits_one_session_t_star_is_a():
    ep, r = _ep([_E, _E, _N])
    w = x.wait_outcome(ep, r, 10)
    assert w["t_star"] == ep["a"] and w["sale_session"] == x.session_add(ep["a"], 1)


def test_wait_sale_exactly_on_a_plus_h_counts_one_session_past_does_not():
    # t* = A+9 -> sells at the open of A+10 = A+h (allowed)
    ep, r = _ep([_E] + [_N] * 9 + [_E, _E, _N])           # idx: S1=0, A=1, A+9=10, A+10=11? see below
    # S1 idx0, A idx1, so A+8 = idx 9 (N), A+9 = idx 10, A+10 = idx 11 (EXIT, EXIT at idx 10 and 11)
    w = x.wait_outcome(ep, r, 10)
    assert w["t_star"] is None and w["sale_kind"] == "close"            # t* would be A+10 > A+h-1
    ep, r = _ep([_E] + [_N] * 8 + [_E, _E, _N])           # EXIT at idx 9 (A+8) and 10 (A+9)
    w = x.wait_outcome(ep, r, 10)
    assert w["t_star"] == x.session_add(ep["a"], 9) and w["sale_kind"] == "open"
    assert w["sale_session"] == x.session_add(ep["a"], 10)


def test_unread_in_the_wait_window_censors_and_missing_reads_censor_too():
    ep, r = _ep([_E, _N, _U, _N])
    assert x.wait_outcome(ep, r, 10)["censored"] is True
    ep, r = _ep([_E, _N, _N, _N])
    del r[x.session_add(ep["a"], 3)]
    assert x.wait_outcome(ep, r, 10)["censored"] is True
    ep, r = _ep([_E, _N, _N, _N])
    r[x.session_add(ep["a"], 12)] = entry(_U)             # beyond A+h-1: not in the window
    assert x.wait_outcome(ep, r, 10)["censored"] is False
    ep, r = _ep([_E, _E, _N])
    r[x.session_add(ep["a"], 5)] = entry(_U)              # after t* = A: not in [S1, t*]
    assert x.wait_outcome(ep, r, 10)["censored"] is False


# ── B ────────────────────────────────────────────────────────────────────────

def px_book(ss, opens, closes):
    return {s: {"open": o, "close": c} for s, o, c in zip(ss, opens, closes)}


def _world(tiers=(_E, _N), h=10, open_a=100.0, close_a=90.0, end_close=110.0, spy_flat=True, extra_after=None):
    ep, r = _ep(list(tiers))
    a_i = _BASE.index(ep["a"])
    opens = [100.0] * len(_BASE)
    closes = [100.0] * len(_BASE)
    opens[a_i], closes[a_i] = open_a, close_a
    for i in range(a_i + 1, len(_BASE)):
        opens[i] = closes[i] = end_close
    px = px_book(_BASE, opens, closes)
    spy = px_book(_BASE, [500.0] * len(_BASE), [500.0] * len(_BASE))
    return ep, r, px, spy


def test_b_is_anchored_at_the_open_of_a_not_its_close_and_close_figure_is_separate():
    ep, r, px, spy = _world()
    w = x.wait_outcome(ep, r, 10)
    b = x.b_values(ep, w, px, spy, 10, _BASE[-1])
    assert b["status"] == "ok"
    assert b["b"] == pytest.approx(10.0)                          # 110 / 100 - 1 vs flat SPY, NOW at the OPEN
    assert b["b_close"] == pytest.approx(100 * (110 / 90 - 1))    # the descriptive close-anchored figure
    assert b["b_beta"] == pytest.approx(10.0) and b["beta_fallback"] is True


def test_b_sign_waiting_beat_spy_positive_and_loss_negative():
    ep, r, px, spy = _world(end_close=95.0)
    assert x.b_values(ep, x.wait_outcome(ep, r, 10), px, spy, 10, _BASE[-1])["b"] == pytest.approx(-5.0)
    spy2 = px_book(_BASE, [500.0] * len(_BASE), [525.0] * len(_BASE))      # SPY +5% close vs open 500
    ep, r, px, _ = _world(end_close=110.0)
    b = x.b_values(ep, x.wait_outcome(ep, r, 10), px, spy2, 10, _BASE[-1])["b"]
    assert b == pytest.approx(10.0 - 5.0)                                  # alpha, not raw return


def test_b_wait_sells_at_the_open_of_t_star_plus_one_and_holds_to_the_close_otherwise():
    ep, r, px, spy = _world(tiers=(_E, _N, _E, _E, _N))
    w = x.wait_outcome(ep, r, 10)
    sale = w["sale_session"]
    px[sale] = {"open": 120.0, "close": 80.0}                              # the open decides, not the close
    assert x.b_values(ep, w, px, spy, 10, _BASE[-1])["b"] == pytest.approx(20.0)
    ep, r, px, spy = _world(tiers=(_E, _N, _E, _N))
    w = x.wait_outcome(ep, r, 10)
    end = x.session_add(ep["a"], 10)
    px[end] = {"open": 50.0, "close": 130.0}                               # holds to the CLOSE of A+h
    assert x.b_values(ep, w, px, spy, 10, _BASE[-1])["b"] == pytest.approx(30.0)


def test_b_maturity_exactly_at_the_checkpoint_is_inclusive():
    ep, r, px, spy = _world()
    w = x.wait_outcome(ep, r, 10)
    end = x.session_add(ep["a"], 10)
    assert x.b_values(ep, w, px, spy, 10, end)["status"] == "ok"
    assert x.b_values(ep, w, px, spy, 10, x.previous_trading_day(end))["status"] == "immature"


def test_missing_forward_close_is_unpriced_with_no_fallback():
    ep, r, px, spy = _world()
    w = x.wait_outcome(ep, r, 10)
    end = x.session_add(ep["a"], 10)
    px[end]["close"] = None
    assert x.b_values(ep, w, px, spy, 10, _BASE[-1])["status"] == "unpriced"
    px[end]["close"] = 110.0
    del spy[ep["a"]]                                                       # no SPY open on A
    assert x.b_values(ep, w, px, spy, 10, _BASE[-1])["status"] == "unpriced"
    ep, r, px, spy = _world()
    w = x.wait_outcome(ep, r, 10)
    assert x.b_values(ep, w, {}, spy, 10, _BASE[-1])["status"] == "unpriced"


def test_censored_episode_is_not_graded():
    ep, r, px, spy = _world(tiers=(_E, _N, _U))
    assert x.b_values(ep, x.wait_outcome(ep, r, 10), px, spy, 10, _BASE[-1])["status"] == "censored"


def test_b_never_reads_a_price_after_the_checkpoint():
    ep, r, px, spy = _world()
    w = x.wait_outcome(ep, r, 10)
    end = x.session_add(ep["a"], 10)
    assert x.b_values(ep, w, px, spy, 10, end)["status"] == "ok"
    assert x._leg(px, end, "close", x.previous_trading_day(end)) is None


def test_beta_is_the_ratio_and_falls_back_below_sixty_valid_returns():
    days = sessions(date(2026, 10, 1), 260)
    rng = np.random.default_rng(7)
    spy_ret = rng.normal(0, 0.01, 259)
    spy_close = 500 * np.cumprod(1 + np.r_[0, spy_ret])
    tk_close = 100 * np.cumprod(1 + np.r_[0, 2.0 * spy_ret])
    spy = {d: {"close": c, "open": c} for d, c in zip(days, spy_close)}
    tk = {d: {"close": c, "open": c} for d, c in zip(days, tk_close)}
    s1 = days[-1]
    assert x.beta(tk, spy, s1) == pytest.approx(2.0, abs=0.05)
    sparse = {d: v for i, (d, v) in enumerate(tk.items()) if i % 2 == 0}   # half the closes missing
    assert x.beta(sparse, spy, s1) is None                                 # < 60 valid returns
    ep, r, px, spy_px = _world()
    w = x.wait_outcome(ep, r, 10)
    assert x.b_values(ep, w, px, spy_px, 10, _BASE[-1], beta_value=None)["beta_fallback"] is True
    bb = x.b_values(ep, w, px, px_book(_BASE, [500.0] * 60, [525.0] * 60), 10, _BASE[-1], beta_value=2.0)
    assert bb["beta_fallback"] is False and bb["b_beta"] == pytest.approx(10.0 - 2.0 * 5.0)


def test_grade_episodes_flags_group_week_and_status_counts():
    ep, r, px, spy = _world()
    eps = x.grade_episodes([ep], {"T": r}, {"T": px}, spy, _BASE[-1])
    assert eps[0]["group"] == x.ONE_DAY and eps[0]["week"] == tuple(ep["s1"].isocalendar())[:2]
    assert x.status_counts(eps, 10)["ok"] == 1
    rows = x.graded_rows(eps, 10)
    assert len(rows) == 1 and rows[0]["b"] == pytest.approx(10.0)


# ── the verdict ──────────────────────────────────────────────────────────────

_V_OK = {"met": True}
_V_NO = {"met": False}


def mk(spec):
    """rows from (ticker, group, week_no, b) tuples."""
    return [{"ticker": t, "group": g, "week": (2026, w), "s1": date(2026, 9, 1), "b": b, "b_beta": b,
             "b_close": b, "beta_fallback": False, "dollars": 1000.0} for t, g, w, b in spec]


def uniform(n_one, n_multi, b, tickers=6):
    return mk([(f"A{i % tickers}", x.ONE_DAY, i, b) for i in range(n_one)]
              + [(f"M{i % tickers}", x.MULTI_DAY, 100 + i, b) for i in range(n_multi)])


def test_floor_boundaries_14_15_7_8_and_4_5_tickers():
    assert x.verdict(uniform(8, 7, 5.0), uniform(8, 7, 5.0), _V_OK)["outcome"] == x.NOT_ENOUGH   # total 15, multi 7
    assert x.verdict(uniform(7, 8, 5.0), uniform(8, 8, 5.0), _V_OK)["outcome"] == x.NOT_ENOUGH   # one-day 7
    assert x.verdict(uniform(7, 7, 5.0), uniform(8, 8, 5.0), _V_OK)["outcome"] == x.NOT_ENOUGH   # total 14
    assert x.verdict(uniform(8, 8, 5.0, tickers=4), uniform(8, 8, 5.0), _V_OK)["outcome"] == x.NOT_ENOUGH
    res = x.verdict(uniform(8, 8, 5.0, tickers=5), uniform(8, 8, 5.0), _V_OK)
    assert res["c1"]["met"] and res["outcome"] == x.PROPOSE


def test_c2_median_exactly_one_passes_and_0_999_fails():
    assert x.verdict(uniform(8, 8, 1.0), uniform(8, 8, 1.0), _V_OK)["outcome"] == x.PROPOSE
    res = x.verdict(uniform(8, 8, 0.999), uniform(8, 8, 1.0), _V_OK)
    assert res["c2"]["met"] is False and res["outcome"] == x.MEASURE


def test_median_zero_gives_keep_and_negative_too():
    assert x.verdict(uniform(8, 8, 0.0), uniform(8, 8, 1.0), _V_OK)["outcome"] == x.KEEP
    assert x.verdict(uniform(8, 8, -2.0), uniform(8, 8, 1.0), _V_OK)["outcome"] == x.KEEP


def test_mean_exactly_zero_is_not_b():
    spec = [(f"A{i % 6}", x.ONE_DAY, i, 1.0) for i in range(6)] + [(f"A{i % 6}", x.ONE_DAY, 10 + i, -3.0) for i in range(2)]
    spec += [(f"M{i % 6}", x.MULTI_DAY, 20 + i, 1.0) for i in range(6)] + [(f"M{i % 6}", x.MULTI_DAY, 30 + i, -3.0) for i in range(2)]
    rows = mk(spec)                                    # 12 x +1.0 and 4 x -3.0: median 1.0, mean exactly 0
    res = x.verdict(rows, uniform(8, 8, 1.0), _V_OK)
    assert res["median10"] == 1.0 and res["mean10"] == 0.0
    assert res["c2"]["met"] is False and res["outcome"] == x.MEASURE


def test_c2_pools_one_day_and_multi_day_the_group_medians_are_descriptive():
    rows = mk([(f"A{i % 6}", x.ONE_DAY, i, 4.0) for i in range(8)] + [(f"M{i % 6}", x.MULTI_DAY, 50 + i, -0.5) for i in range(9)])
    res = x.verdict(rows, uniform(8, 8, 1.0), _V_OK)
    assert res["median10"] == -0.5 and res["median10_one"] == 4.0 and res["median10_multi"] == -0.5
    assert res["outcome"] == x.KEEP                          # the POOLED median decides


def test_c3_needs_fifteen_at_twenty_and_a_positive_median():
    r10 = uniform(8, 8, 5.0)
    short = x.verdict(r10, uniform(7, 7, 5.0), _V_OK)
    assert short["c3"]["status"] == x.NOT_ENOUGH and short["outcome"] == x.MEASURE
    assert x.verdict(r10, uniform(8, 7, 5.0), _V_OK)["outcome"] == x.PROPOSE            # exactly 15
    assert x.verdict(r10, uniform(8, 8, 0.0), _V_OK)["c3"]["status"] == "NOT MET"
    assert x.verdict(r10, uniform(8, 8, 0.0), _V_OK)["outcome"] == x.MEASURE


def _tk(prefix):
    """A fresh ticker per call, so every row is its own name unless a test says otherwise."""
    _tk.n += 1
    return f"{prefix}{_tk.n}"


_tk.n = 0


def test_c4_leave_the_busiest_week_out_including_a_tie():
    big = mk([(_tk("A"), x.ONE_DAY, 1, 10.0) for _ in range(5)]
             + [(_tk("A"), x.ONE_DAY, 10 + i, 1.0) for i in range(3)]
             + [(_tk("M"), x.MULTI_DAY, 1, 10.0) for _ in range(4)]
             + [(_tk("M"), x.MULTI_DAY, 30 + i, -1.0) for i in range(4)])
    r2 = x.verdict(big, uniform(8, 8, 1.0), _V_OK)
    assert r2["c1"]["met"] and r2["c2"]["met"]
    assert r2["c4"]["week"] == [((2026, 1), False)] and r2["outcome"] == x.MEASURE
    tied = mk([(_tk("A"), x.ONE_DAY, 1, 10.0) for _ in range(4)]
              + [(_tk("A"), x.ONE_DAY, 2, -10.0) for _ in range(4)]
              + [(_tk("M"), x.MULTI_DAY, 1, 10.0) for _ in range(2)]
              + [(_tk("M"), x.MULTI_DAY, 2, -10.0) for _ in range(2)]
              + [(_tk("M"), x.MULTI_DAY, 3 + i, 1.0) for i in range(4)])
    assert x._busiest(tied, lambda r: r["week"]) == [(2026, 1), (2026, 2)]  # a tie: both removed in turn
    r3 = x.verdict(tied, uniform(8, 8, 1.0), _V_OK)
    assert r3["c1"]["met"] and r3["c2"]["met"]
    assert r3["c4"]["week"] == [((2026, 1), False), ((2026, 2), True)] and r3["c4"]["met"] is False
    spread = mk([(_tk("A"), x.ONE_DAY, 10 + i, 2.0) for i in range(8)] + [(_tk("M"), x.MULTI_DAY, 40 + i, 2.0) for i in range(8)])
    assert x.verdict(spread, uniform(8, 8, 1.0), _V_OK)["c4"]["met"] is True


def _ticker_world():
    """Two tied busiest tickers TA (+10, 5 rows) and TB (-10, 5 rows) plus seven single-row names:
    removing TA leaves the median below zero; removing TB leaves it positive."""
    spec = [("TA", x.ONE_DAY, 1 + i, 10.0) for i in range(3)] + [("TA", x.MULTI_DAY, 10 + i, 10.0) for i in range(2)]
    spec += [("TB", x.ONE_DAY, 20 + i, -10.0) for i in range(3)] + [("TB", x.MULTI_DAY, 30 + i, -10.0) for i in range(2)]
    spec += [("P1", x.MULTI_DAY, 60, 1.0), ("P2", x.MULTI_DAY, 61, 1.0), ("P3", x.MULTI_DAY, 62, 1.0),
             ("P5", x.MULTI_DAY, 63, 1.0), ("P4", x.ONE_DAY, 64, 1.0), ("N1", x.ONE_DAY, 65, -0.5),
             ("N2", x.ONE_DAY, 66, -0.5)]
    return mk(spec)


def test_c4_leave_the_busiest_ticker_out_including_a_tie():
    rows = _ticker_world()
    assert x._busiest(rows, lambda r: r["ticker"]) == ["TA", "TB"]
    res = x.verdict(rows, uniform(8, 8, 1.0), _V_OK)
    assert res["c1"]["met"] and res["c2"]["met"]
    assert dict(res["c4"]["ticker"]) == {"TA": False, "TB": True}         # each tied ticker removed in turn
    assert res["c4"]["met"] is False and res["outcome"] == x.MEASURE
    solo = mk([(_tk("T"), x.ONE_DAY, 10 + i, 1.0) for i in range(8)] + [(_tk("U"), x.MULTI_DAY, 40 + i, 1.0) for i in range(8)])
    assert x.verdict(solo, uniform(8, 8, 1.0), _V_OK)["c4"]["met"] is True


def test_c4_beta_adjusted_leg_and_fallback_count():
    rows = uniform(8, 8, 5.0)
    for r in rows:
        r["b_beta"] = -1.0
        r["beta_fallback"] = False
    rows[0]["beta_fallback"] = True
    res = x.verdict(rows, uniform(8, 8, 1.0), _V_OK)
    assert res["c4"]["beta"] is False and res["c4"]["beta_fallbacks"] == 1 and res["outcome"] == x.MEASURE


def test_replay_not_validated_dominates_and_not_enough_data_never_prints_keep_or_not_met():
    res = x.verdict(uniform(8, 8, 5.0), uniform(8, 8, 5.0), _V_NO)
    assert res["outcome"] == x.NOT_VALIDATED and res["c2"] is None
    ned = x.verdict(uniform(3, 3, 0.0), uniform(3, 3, 0.0), _V_OK)
    assert ned["outcome"] == x.NOT_ENOUGH
    for kind in (None, x.COUNTED_READS[0]):
        text = "\n".join(x.criteria_lines(ned) + x.verdict_lines(ned, counted_read=kind, confirming=False, population=True))
        assert "KEEP" not in text and "NOT MET" not in text
    counted = x.verdict_lines(ned, counted_read=x.COUNTED_READS[0], confirming=False, population=True)
    assert "KEEP" not in counted[-1] and counted[-1].endswith(x.NOT_ENOUGH)


def test_close_anchored_figure_never_reaches_the_verdict():
    rows = uniform(8, 8, 5.0)
    for r in rows:
        r["b_close"] = -99.0
    assert x.verdict(rows, uniform(8, 8, 1.0), _V_OK)["outcome"] == x.PROPOSE
    assert x.verdict(uniform(8, 8, 5.0), uniform(8, 8, 1.0), _V_OK)["median10"] == 5.0


def test_verdict_line_exact_format_informational_and_validate_only_and_no_verdict():
    res = x.verdict(uniform(8, 8, 5.0), uniform(8, 8, 5.0), _V_OK)
    counted = x.verdict_lines(res, counted_read=date(2027, 1, 12), confirming=False, population=True)
    assert counted[-1] == f"VERDICT (counted read 2027-01-12, close-basis): {x.PROPOSE}"
    info = x.verdict_lines(res, counted_read=None, confirming=False, population=True)
    assert info[-1] == "VERDICT (informational, close-basis): INFORMATIONAL — not counted"
    assert info[0].startswith("Outcome if this were a counted read")
    assert x.verdict_lines(res, counted_read=None, confirming=False, population=False)[-1].endswith(x.NO_VERDICT_LINE)
    vo = x.verdict_lines(res, counted_read=None, confirming=False, population=True, validate_only=True, v_met=True)
    assert vo == ["VERDICT (validate-only, close-basis): REPLAY VALIDATED (validate-only)"]
    nv = x.verdict_lines(x.verdict(uniform(8, 8, 5.0), [], _V_NO), counted_read=date(2027, 1, 12),
                         confirming=False, population=True)
    assert nv[-1].endswith(x.NOT_VALIDATED)


def test_confirming_and_sunset_consequences():
    prop = x.verdict(uniform(8, 8, 5.0), uniform(8, 8, 5.0), _V_OK)
    conf = x.verdict_lines(prop, counted_read=date(2027, 2, 15), confirming=True, population=True)
    assert "confirmed" in conf[0]
    meas = x.verdict(uniform(8, 8, 0.5), uniform(8, 8, 5.0), _V_OK)
    notconf = x.verdict_lines(meas, counted_read=date(2027, 2, 15), confirming=True, population=True)
    assert "closes the question as KEEP" in notconf[0]
    sunset = x.verdict_lines(meas, counted_read=x.SUNSET_READ, confirming=False, population=True)
    assert "closes as KEEP" in sunset[0]
    ned = x.verdict(uniform(2, 2, 5.0), [], _V_OK)
    assert "closes as KEEP" in x.verdict_lines(ned, counted_read=x.SUNSET_READ, confirming=False, population=True)[0]
    keep = x.verdict(uniform(8, 8, 0.0), [], _V_OK)
    assert "closes the question" in x.verdict_lines(keep, counted_read=x.COUNTED_READS[0], confirming=False, population=True)[0]


# ── validation gate (V) ──────────────────────────────────────────────────────

_VS = sessions(date(2026, 12, 9), 14)                       # 14 sessions in Dec 2026
_VRAW = {"AAA": raw_frame(sessions(date(2026, 12, 10), 80), np.full(80, 100.0))}
_VCOLS = ["source", "assessed", "price_cached", "basis", "price_session", "session_date", "ticker", "tier", "price"]


def sight(sess, tier, **kw):
    row = {"source": "cron_premarket", "assessed": "true", "price_cached": "false", "basis": "full",
           "price_session": str(sess), "session_date": str(x.next_session(sess)), "ticker": "AAA",
           "tier": tier, "price": 100.0}
    row.update(kw)
    return row


def sdf(rows):
    return pd.DataFrame(rows, columns=_VCOLS)


def replays_for(exit_sessions, all_sessions=_VS):
    return {"AAA": {s: entry(_E if s in exit_sessions else _N) for s in all_sessions}}


def test_v_met_at_exactly_point_eight_over_ten_recorded_days():
    rows = [sight(s, "EXIT") for s in _VS[:10]] + [sight(s, "NONE") for s in _VS[10:]]
    v = x.validate_replay(sdf(rows), None, replays_for(set(_VS[:8])), _VRAW, as_of=date(2026, 12, 31))
    assert v["recall"] == 0.8 and v["recall_n"] == 10 and v["precision"] == 1.0 and v["met"]
    v7 = x.validate_replay(sdf(rows), None, replays_for(set(_VS[:7])), _VRAW, as_of=date(2026, 12, 31))
    assert v7["recall"] == 0.7 and not v7["met"]


def test_v_nine_recorded_exit_days_is_not_validated():
    rows = [sight(s, "EXIT") for s in _VS[:9]] + [sight(s, "NONE") for s in _VS[9:]]
    v = x.validate_replay(sdf(rows), None, replays_for(set(_VS[:9])), _VRAW, as_of=date(2026, 12, 31))
    assert v["recall"] == 1.0 and v["recall_n"] == 9 and not v["recall_ok"] and not v["met"]


def test_v_precision_is_replay_exit_sessions_the_sightings_recorded_as_exit():
    rows = [sight(s, "EXIT") for s in _VS[:10]] + [sight(s, "NONE") for s in _VS[10:]]
    ok = x.validate_replay(sdf(rows), None, replays_for(set(_VS[:10]) | {_VS[10]}), _VRAW, as_of=date(2026, 12, 31))
    assert ok["precision"] == pytest.approx(10 / 11) and ok["met"]
    bad = x.validate_replay(sdf(rows), None, replays_for(set(_VS)), _VRAW, as_of=date(2026, 12, 31))
    assert bad["precision"] == pytest.approx(10 / 14) and not bad["met"]
    assert {d["session"] for d in bad["disagreements"]} == set(_VS[10:])


def test_v_no_replay_exit_on_any_validation_row_means_precision_unmeasured_and_not_met():
    rows = [sight(s, "EXIT") for s in _VS[:10]]
    v = x.validate_replay(sdf(rows), None, replays_for(set()), _VRAW, as_of=date(2026, 12, 31))
    assert v["precision"] is None and v["precision_measured"] is False and not v["met"]
    assert any("UNMEASURED" in ln for ln in x.validation_lines(v))


def test_v_only_clean_sightings_rows_count():
    base = [sight(s, "EXIT") for s in _VS[:10]]
    dirty = [sight(_VS[10], "EXIT", price_cached="true"), sight(_VS[11], "EXIT", basis="depth"),
             sight(_VS[12], "EXIT", assessed="false"), sight(_VS[13], "EXIT", source="cron_scan"),
             sight(_VS[10], "EXIT", price=100.6), sight(_VS[11], "EXIT", price=None)]
    v = x.validate_replay(sdf(base + dirty), None, replays_for(set(_VS[:10])), _VRAW, as_of=date(2026, 12, 31))
    assert v["recall_n"] == 10 and v["validation_rows"] == 10 and v["excluded"]["sightings_unclean"] == 6
    inside = x.validate_replay(sdf([sight(_VS[0], "EXIT", price=100.49)]), None, replays_for({_VS[0]}), _VRAW, as_of=date(2026, 12, 31))
    assert inside["recall_n"] == 1                                         # within 0.5% counts
    outside = x.validate_replay(sdf([sight(_VS[0], "EXIT", price=100.51)]), None, replays_for({_VS[0]}), _VRAW, as_of=date(2026, 12, 31))
    assert outside["recall_n"] == 0


def test_v_as_of_cut_drops_later_sessions():
    rows = [sight(s, "EXIT") for s in _VS[:10]]
    v = x.validate_replay(sdf(rows), None, replays_for(set(_VS[:10])), _VRAW, as_of=_VS[4])
    # sessions 0..3 were recorded on or before as_of; session 4 was judged on as_of but RECORDED the next
    # session (session_date after as_of), so it and the later ones are cut: 6 rows
    assert v["recall_n"] == 4 and v["excluded"]["after_as_of"] == 6


def test_v_as_of_cut_drops_a_sighting_recorded_after_the_checkpoint_even_if_it_judges_the_checkpoint():
    row = sight(_VS[3], "EXIT", session_date=str(x.next_session(_VS[3])))     # price_session = the checkpoint
    v = x.validate_replay(sdf([row]), None, replays_for({_VS[3]}), _VRAW, as_of=_VS[3])
    assert v["recall_n"] == 0 and v["validation_rows"] == 0 and v["excluded"]["after_as_of"] == 1
    # the as-of check comes BEFORE the price check: an off-price late row counts as after_as_of, not unclean
    late_off = sight(_VS[3], "EXIT", session_date=str(x.next_session(_VS[3])), price=50.0)
    v2 = x.validate_replay(sdf([late_off]), None, replays_for({_VS[3]}), _VRAW, as_of=_VS[3])
    assert v2["excluded"]["after_as_of"] == 1 and v2["excluded"]["sightings_unclean"] == 0
    ok = sight(_VS[3], "EXIT", session_date=str(_VS[3]))
    assert x.validate_replay(sdf([ok]), None, replays_for({_VS[3]}), _VRAW, as_of=_VS[3])["recall_n"] == 1


def test_v_as_of_cut_drops_an_exit_signal_surfaced_the_day_after_the_checkpoint():
    # judged on the 12-01 close, surfaced pre-open on 12-02: as_of = 12-01 must not see it
    row = sig("2026-12-02", "2026-12-02 12:00:00+00")
    rp = {"AAA": {s: entry(_E) for s in sessions(date(2026, 12, 10), 90)}}
    cut = x.validate_replay(None, sgdf([row]), rp, _ROOMY, as_of=date(2026, 12, 1))
    assert cut["recall_n"] == 0 and cut["excluded"]["after_as_of"] == 1
    kept = x.validate_replay(None, sgdf([row]), rp, _ROOMY, as_of=date(2026, 12, 2))
    assert kept["recall_n"] == 1


_SCOLS = ["signal_type", "signal_date", "surfaced_at", "price_at_signal", "ticker", "pnl_pct"]


def sig(signal_date, surfaced, price=100.0, typ="EXIT", pnl=None):
    return {"signal_type": typ, "signal_date": str(signal_date), "surfaced_at": surfaced,
            "price_at_signal": price, "ticker": "AAA", "pnl_pct": pnl}


def sgdf(rows):
    return pd.DataFrame(rows, columns=_SCOLS)


_ROOMY = {"AAA": raw_frame(sessions(date(2026, 12, 10), 90), np.full(90, 100.0))}


def _sig_recall(rows, replay_exit):
    rp = {"AAA": {s: entry(_E if s in replay_exit else _N) for s in sessions(date(2026, 12, 10), 90)}}
    return x.validate_replay(None, sgdf(rows), rp, _ROOMY, as_of=date(2026, 12, 31))


def test_v_exit_signals_dated_before_nov_first_are_ignored_and_nov_second_counts():
    # 2026-10-31 is a Saturday: a Friday 10-30 row stands in for "before 2026-11-01"
    early = _sig_recall([sig("2026-10-30", "2026-10-30 12:00:00+00")], set())
    assert early["recall_n"] == 0 and early["excluded"]["signals_not_exit_or_early"] == 1
    late = _sig_recall([sig("2026-11-02", "2026-11-02 12:00:00+00")], {date(2026, 10, 30)})
    assert late["recall_n"] == 1 and late["recall_hits"] == 1             # judged on the 10-30 close
    assert late["recall_by_source"] == {"sightings": (0, 0), "exit_signals": (1, 1)}


def test_v_exit_signals_after_the_open_or_off_price_or_not_exit_are_ignored():
    after_open = _sig_recall([sig("2026-12-02", "2026-12-02 15:00:00+00")], set())       # 10:00 EST
    assert after_open["recall_n"] == 0 and after_open["excluded"]["signals_not_pre_open"] == 1
    off = _sig_recall([sig("2026-12-02", "2026-12-02 12:00:00+00", price=101.0)], set())
    assert off["recall_n"] == 0 and off["excluded"]["signals_price_off"] == 1
    trim = _sig_recall([sig("2026-12-02", "2026-12-02 12:00:00+00", typ="TRIM")], set())
    assert trim["recall_n"] == 0
    naive = _sig_recall([sig("2026-12-02", "2026-12-02 12:00:00")], set())
    assert naive["recall_n"] == 0 and naive["excluded"]["signals_naive_or_unparseable"] == 1
    junk = _sig_recall([sig("2026-12-02", "not a time")], set())
    assert junk["excluded"]["signals_naive_or_unparseable"] == 1


def test_v_time_context_dst_after_hours_and_half_day():
    # fall-back day 2026-11-01: on Monday 11-02 the ET offset is -05:00. 14:00Z = 09:00 EST: pre-open
    # (read with the old EDT offset it would be 10:00 and wrongly open)
    assert _sig_recall([sig("2026-11-02", "2026-11-02 14:00:00+00")], {date(2026, 10, 30)})["recall_n"] == 1
    assert _sig_recall([sig("2026-11-02", "2026-11-02 14:30:00+00")], set())["recall_n"] == 0   # 09:30 EST = the open
    # after-hours build: 17:00 EST is after the close
    assert _sig_recall([sig("2026-12-02", "2026-12-02 22:00:00+00")], set())["recall_n"] == 0
    # the morning after Thanksgiving's half day (Fri 11-27, closes 13:00): a Friday pre-open row is judged on
    # Wednesday 11-25, the last session before the holiday
    r = _sig_recall([sig("2026-11-27", "2026-11-27 12:00:00+00")], {date(2026, 11, 25)})
    assert r["recall_n"] == 1 and r["recall_hits"] == 1
    # a read after the 13:00 half-day close is after_close even though a full day would still be open
    assert _sig_recall([sig("2026-11-27", "2026-11-27 19:00:00+00")], set())["recall_n"] == 0


def test_v_a_ticker_session_in_both_sources_counts_once_and_recall_is_by_source():
    s = date(2026, 12, 1)
    rows = [sight(s, "EXIT", session_date="2026-12-02")]
    sg = sgdf([sig("2026-12-02", "2026-12-02 12:00:00+00")])                # judged on 12-01 too
    v = x.validate_replay(sdf(rows), sg, replays_for({s}), _VRAW, as_of=date(2026, 12, 31))
    assert v["recall_n"] == 1 and v["recall_by_source"] == {"sightings": (1, 1), "exit_signals": (1, 1)}


def test_surfaced_hour_distribution_reads_et_hours_for_aware_times_only():
    sg = sgdf([sig("2026-12-02", "2026-12-02 12:30:00+00"), sig("2026-12-02", "2026-12-02 13:10:00+00"),
               sig("2026-12-02", "2026-12-02 12:30:00"), sig("2026-12-02", "2026-12-02 12:30:00+00", typ="TRIM")])
    assert x.surfaced_hour_distribution(sg) == {7: 1, 8: 1}


def test_validation_lines_print_the_disagreement_list():
    rows = [sight(s, "EXIT") for s in _VS[:10]]
    v = x.validate_replay(sdf(rows), None, replays_for(set(_VS[:8])), _VRAW, as_of=date(2026, 12, 31))
    text = "\n".join(x.validation_lines(v, hours={8: 3}))
    assert "REPLAY VALIDATION (V): MET" in text and "disagreements (2)" in text and "08h 3" in text


def _fh_replay(n_exit=10, n_fh=2, held=True, tier=None, frozen=True):
    """EXIT on _VS[:n_exit], then n_fh sessions that are frozen (and held or not) reading `tier`."""
    tier = x.NO_TIER if tier is None else tier
    rp = {s: entry(_E) for s in _VS[:n_exit]}
    rp.update({s: {**entry(tier, held=held), "frozen": frozen} for s in _VS[n_exit:n_exit + n_fh]})
    return {"AAA": rp}


def test_v_leaves_frozen_and_held_sessions_out_with_a_count():
    rows = [sight(s, "EXIT") for s in _VS[:12]]
    v = x.validate_replay(sdf(rows), None, _fh_replay(), _VRAW, as_of=date(2026, 12, 31))
    assert v["recall_n"] == 10 and v["recall"] == 1.0 and v["validation_rows"] == 10
    assert v["frozen_held_left_out"] == {"recorded_exit": 2, "validation_rows": 2}
    assert not any(d["session"] in (_VS[10], _VS[11]) for d in v["disagreements"])
    assert "frozen_held_left_out" not in v["excluded"]
    # frozen but NOT held: the owner really was out, so the replay is judged
    nh = x.validate_replay(sdf(rows), None, _fh_replay(held=False), _VRAW, as_of=date(2026, 12, 31))
    assert nh["recall_n"] == 12 and nh["recall_hits"] == 10 and len(nh["disagreements"]) == 2
    assert nh["frozen_held_left_out"] == {"recorded_exit": 0, "validation_rows": 0}
    # held but frozen False (an explicit flag, not a frozen session): judged
    nf = x.validate_replay(sdf(rows), None, _fh_replay(frozen=False), _VRAW, as_of=date(2026, 12, 31))
    assert nf["recall_n"] == 12 and nf["frozen_held_left_out"] == {"recorded_exit": 0, "validation_rows": 0}


def test_v_frozen_held_left_out_counts_signals_only_keys_and_counts_a_shared_key_once():
    s = date(2026, 12, 1)
    fh = {"AAA": {s: {**entry(x.NO_TIER, held=True), "frozen": True}}}
    sg = sgdf([sig("2026-12-02", "2026-12-02 12:00:00+00")])                # judged on 12-01
    only_sig = x.validate_replay(None, sg, fh, _VRAW, as_of=date(2026, 12, 31))
    assert only_sig["recall_n"] == 0 and only_sig["recall_by_source"]["exit_signals"] == (0, 0)
    assert only_sig["frozen_held_left_out"] == {"recorded_exit": 1, "validation_rows": 0}
    both = x.validate_replay(sdf([sight(s, "EXIT", session_date="2026-12-02")]), sg, fh, _VRAW,
                             as_of=date(2026, 12, 31))
    assert both["recall_n"] == 0 and both["frozen_held_left_out"] == {"recorded_exit": 1, "validation_rows": 1}


def test_v_precision_excludes_a_frozen_held_replay_exit():
    rows = [sight(s, "EXIT") for s in _VS[:10]] + [sight(_VS[10], "NONE")]
    v = x.validate_replay(sdf(rows), None, _fh_replay(n_fh=1, tier=_E), _VRAW, as_of=date(2026, 12, 31))
    assert v["precision_n"] == 10 and v["precision"] == 1.0 and v["disagreements"] == []
    assert v["frozen_held_left_out"] == {"recorded_exit": 0, "validation_rows": 1}
    # the same row with the replay NOT frozen-and-held IS a disagreement
    nf = x.validate_replay(sdf(rows), None, _fh_replay(n_fh=1, tier=_E, frozen=False), _VRAW,
                           as_of=date(2026, 12, 31))
    assert nf["precision_n"] == 11 and len(nf["disagreements"]) == 1


def test_validation_lines_print_the_frozen_held_line_even_when_zero():
    rows = [sight(s, "EXIT") for s in _VS[:12]]
    v = x.validate_replay(sdf(rows), None, _fh_replay(), _VRAW, as_of=date(2026, 12, 31))
    text = "\n".join(x.validation_lines(v))
    assert ("  frozen-and-held sessions left out (a re-buy inside a post-sale freeze; the live row judged "
            "the re-bought position): recorded EXIT 2, sightings validation rows 2") in text
    z = x.validate_replay(sdf(rows[:10]), None, replays_for(set(_VS[:10])), _VRAW, as_of=date(2026, 12, 31))
    assert "recorded EXIT 0, sightings validation rows 0" in "\n".join(x.validation_lines(z))
    old = {k: val for k, val in z.items() if k != "frozen_held_left_out"}
    assert "frozen-and-held" not in "\n".join(x.validation_lines(old))


# ── late-logged trades (owner decision 2026-12-30: the CRWD 2026-11-23 shape) ─

_LS = date(2026, 12, 1)                                     # the judged session (a Tuesday)
_LSIG_AT = "2026-12-02 12:00:00+00"                         # surfaced 07:00 ET on 12-02: judges 12-01


def _ll_raw(close):
    return {"AAA": raw_frame(sessions(date(2026, 12, 10), 80), np.full(80, float(close)))}


def _ll_replays(tier=None, avg=213.0, traded=True, avg_before_t=215.0, **extra):
    e = {**entry(x.NO_TIER if tier is None else tier), "avg": avg, "traded_on_t": traded,
         "avg_before_t": avg_before_t, **extra}
    return {"AAA": {_LS: e}}


def _ll_validate(pnl, *, price=208.97, avg=213.0, traded=True, tier=None, sightings=None,
                 avg_before_t=215.0, **extra):
    # the CRWD shape: recorded -2.8 at 208.97 is the pre-trade position (avg 215), not the journal's (213)
    sg = sgdf([sig("2026-12-02", _LSIG_AT, price=price, pnl=pnl)])
    return x.validate_replay(sightings, sg, _ll_replays(tier, avg, traded, avg_before_t, **extra),
                             _ll_raw(price), as_of=date(2026, 12, 31))


def test_v_sets_aside_a_late_logged_trade_when_the_pnl_does_not_match_the_journal_position():
    v = _ll_validate(-2.8)                              # 208.97 / 213 - 1 = -1.89%, recorded -2.8%
    assert v["recall_n"] == 0 and v["recall_by_source"]["exit_signals"] == (0, 0)
    assert v["late_logged_left_out"] == {"recorded_exit": 1, "validation_rows": 0}
    assert v["disagreements"] == [] and v["recorded"] == []
    assert v["frozen_held_left_out"] == {"recorded_exit": 0, "validation_rows": 0}


def test_v_still_counts_the_row_without_a_same_day_trade_a_matching_pnl_or_a_missing_pnl():
    no_trade = _ll_validate(-2.8, traded=False)         # e.g. a split / price-scaling fault: stays a miss
    assert no_trade["recall_n"] == 1 and no_trade["recall_hits"] == 0
    assert no_trade["late_logged_left_out"] == {"recorded_exit": 0, "validation_rows": 0}
    assert [d["kind"] for d in no_trade["disagreements"]] == ["recorded EXIT, replay NONE"]
    match = _ll_validate(-1.9)                          # journal position's P&L is -1.89%
    assert match["recall_n"] == 1 and match["late_logged_left_out"]["recorded_exit"] == 0
    assert _ll_validate(None)["recall_n"] == 1          # no recorded P&L: never set aside
    assert _ll_validate(float("nan"))["recall_n"] == 1
    assert _ll_validate(None)["late_logged_left_out"]["recorded_exit"] == 0
    for avg in (None, 0.0, -5.0):                       # no usable avg: never set aside
        v = _ll_validate(-2.8, avg=avg)
        assert v["recall_n"] == 1 and v["late_logged_left_out"]["recorded_exit"] == 0
    assert _ll_validate(-2.8, traded=None)["recall_n"] == 1     # only an explicit True sets aside


def test_v_late_logged_pnl_tolerance_is_strict_at_the_boundary():
    # avg 100, price 99: the journal position's P&L is -1.0 (the as-of close is 99, within the price band)
    at = _ll_validate(-1.1, price=99.0, avg=100.0)                  # off by exactly 0.1 pp: counted
    assert at["recall_n"] == 1 and at["late_logged_left_out"]["recorded_exit"] == 0
    past = _ll_validate(-1.2, price=99.0, avg=100.0, avg_before_t=100.2)  # off 0.2 pp, (c) holds: set aside
    assert past["recall_n"] == 0 and past["late_logged_left_out"]["recorded_exit"] == 1
    above = _ll_validate(-0.9, price=99.0, avg=100.0)               # the other side of the boundary
    assert above["recall_n"] == 1
    assert x.PNL_MATCH_TOLERANCE_PP == 0.1


def test_v_late_logged_pre_trade_match_tolerance_is_inclusive_at_the_boundary():
    # (b) holds (journal avg 100 gives -1.0, recorded -2.0); (c) is the pre-trade position's P&L vs recorded
    def pre(p_pre):
        return _ll_validate(-2.0, price=99.0, avg=100.0, avg_before_t=99.0 / (1 + p_pre / 100.0))
    at = pre(-1.9)                                                  # off by exactly 0.1 pp: matches (<=)
    assert at["recall_n"] == 0 and at["late_logged_left_out"]["recorded_exit"] == 1
    past = pre(-1.8)                                                # off by 0.2 pp: no match, counted
    assert past["recall_n"] == 1 and past["late_logged_left_out"]["recorded_exit"] == 0


def test_v_late_logged_key_leaves_the_sightings_validation_row_and_precision_too():
    row = sight(_LS, "EXIT", price=208.97, session_date="2026-12-02")
    v = _ll_validate(-2.8, sightings=sdf([row]), tier=_E)           # replay EXIT on a recorded-EXIT row
    assert v["late_logged_left_out"] == {"recorded_exit": 1, "validation_rows": 1}
    assert v["validation_rows"] == 0 and v["precision_n"] == 0 and v["recall_n"] == 0
    assert v["recall_by_source"] == {"sightings": (0, 0), "exit_signals": (0, 0)}
    # without the P&L mismatch the same sightings row stays a validation row and is judged
    kept = _ll_validate(-1.9, sightings=sdf([row]), tier=_E)
    assert kept["validation_rows"] == 1 and kept["precision_n"] == 1 and kept["recall_n"] == 1
    # a sightings-only key has no recorded P&L, so it is never set aside by this rule
    only_sight = x.validate_replay(sdf([row]), None, _ll_replays(), _ll_raw(208.97), as_of=date(2026, 12, 31))
    assert only_sight["recall_n"] == 1 and only_sight["late_logged_left_out"] == {"recorded_exit": 0, "validation_rows": 0}


def test_v_frozen_held_key_is_counted_once_in_frozen_held_not_in_late_logged():
    v = _ll_validate(-2.8, frozen=True, held=True)
    assert v["frozen_held_left_out"] == {"recorded_exit": 1, "validation_rows": 0}
    assert v["late_logged_left_out"] == {"recorded_exit": 0, "validation_rows": 0}
    assert v["recall_n"] == 0


def test_replay_close_tiers_carry_the_avg_read_and_whether_the_journal_traded_that_session():
    rows = (_BUY,
            (2, "AAA", "BUY", 5, 130.0, "2026-12-02T15:00:00Z"),           # avg after: 110
            (3, "AAA", "SELL", 15, 120.0, "2026-12-04T15:00:00Z"))         # a full sale
    r = _crash_replay(*rows)
    assert r[date(2026, 12, 1)]["avg"] == pytest.approx(100.0) and r[date(2026, 12, 1)]["traded_on_t"] is False
    assert r[date(2026, 12, 2)]["avg"] == pytest.approx(110.0) and r[date(2026, 12, 2)]["traded_on_t"] is True
    assert r[date(2026, 12, 3)]["avg"] == pytest.approx(110.0) and r[date(2026, 12, 3)]["traded_on_t"] is False
    assert r[date(2026, 11, 20)]["traded_on_t"] is True                    # the first buy's own session
    # the full-sale session: frozen from here with the last avg, and the journal traded on it
    assert r[date(2026, 12, 4)]["frozen"] is True and r[date(2026, 12, 4)]["traded_on_t"] is True
    assert r[date(2026, 12, 4)]["avg"] == pytest.approx(110.0)
    assert r[date(2026, 12, 7)]["frozen"] is True and r[date(2026, 12, 7)]["traded_on_t"] is False
    assert r[date(2026, 12, 7)]["avg"] == pytest.approx(110.0)             # the frozen avg
    # avg_before_t: the journal position from trades dated strictly before t; only computed on a trade day
    assert r[date(2026, 12, 2)]["avg_before_t"] == pytest.approx(100.0)    # the pre-trade avg
    assert r[date(2026, 12, 4)]["avg_before_t"] == pytest.approx(110.0)    # the full-sale day
    assert r[date(2026, 11, 20)]["avg_before_t"] is None                   # not held before the first buy
    for d in (date(2026, 12, 1), date(2026, 12, 3), date(2026, 12, 7)):    # no trade that day
        assert r[d]["avg_before_t"] is None


def test_validation_lines_print_the_late_logged_line_even_when_zero():
    v = _ll_validate(-2.8)
    text = "\n".join(x.validation_lines(v))
    assert ("  late-logged trades left out (a journal trade dated the judged session and a recorded "
            "P&L that matches the position before that trade and not the journal position's "
            "(tolerance 0.1 pp); the live row judged the position before the trade was logged): "
            "recorded EXIT 1, sightings validation rows 0") in text
    z = _ll_validate(-1.9)
    assert "recorded EXIT 0, sightings validation rows 0" in "\n".join(x.validation_lines(z))
    old = {k: val for k, val in z.items() if k != "late_logged_left_out"}
    assert "late-logged" not in "\n".join(x.validation_lines(old))


def test_v_late_logged_needs_the_recorded_pnl_to_match_the_position_before_the_trade():
    ok = _ll_validate(-2.8)                              # avg_before_t 215: 208.97 / 215 - 1 = -2.80%
    assert ok["late_logged_keys"] == [("AAA", _LS)] and ok["recall_n"] == 0
    drift = _ll_validate(-2.8, avg_before_t=230.0)       # pre-trade P&L -9.1%: neither position: a drift fault
    assert drift["recall_n"] == 1 and drift["late_logged_left_out"]["recorded_exit"] == 0
    assert drift["late_logged_keys"] == []
    assert [d["kind"] for d in drift["disagreements"]] == ["recorded EXIT, replay NONE"]
    missing = _ll_validate(-2.8, avg_before_t=None)      # no pre-trade position: never set aside
    assert missing["recall_n"] == 1 and missing["late_logged_keys"] == []
    for bad in (0.0, -3.0):
        v = _ll_validate(-2.8, avg_before_t=bad)
        assert v["recall_n"] == 1 and v["late_logged_keys"] == []
    absent = _ll_replays()
    del absent["AAA"][_LS]["avg_before_t"]               # an entry from before this field existed
    sg = sgdf([sig("2026-12-02", _LSIG_AT, price=208.97, pnl=-2.8)])
    v = x.validate_replay(None, sg, absent, _ll_raw(208.97), as_of=date(2026, 12, 31))
    assert v["recall_n"] == 1 and v["late_logged_keys"] == []


def test_v_late_logged_any_recorded_row_that_qualifies_sets_the_key_aside():
    sg = sgdf([sig("2026-12-02", _LSIG_AT, price=208.97, pnl=-9.0),     # (b) holds, (c) fails
               sig("2026-12-02", "2026-12-02 12:30:00+00", price=208.97, pnl=-2.8)])   # both hold
    v = x.validate_replay(None, sg, _ll_replays(), _ll_raw(208.97), as_of=date(2026, 12, 31))
    assert v["late_logged_keys"] == [("AAA", _LS)] and v["recall_n"] == 0
    only_bad = sgdf([sig("2026-12-02", _LSIG_AT, price=208.97, pnl=-9.0)])
    v2 = x.validate_replay(None, only_bad, _ll_replays(), _ll_raw(208.97), as_of=date(2026, 12, 31))
    assert v2["late_logged_keys"] == [] and v2["recall_n"] == 1


def test_v_a_late_logged_partial_sell_is_counted_because_the_avg_does_not_move():
    rows = (_BUY, (2, "AAA", "SELL", 4, 95.0, "2026-12-01T15:00:00Z"))      # t = 12-01, avg unchanged
    r = _crash_replay(*rows)
    e = r[_LS]
    assert e["traded_on_t"] is True and e["avg"] == pytest.approx(100.0)
    assert e["avg_before_t"] == pytest.approx(100.0)
    raw = raw_frame(_SS, np.full(200, 90.0))
    for pnl in (-10.0, -2.8):               # matches the journal position / matches neither: both counted
        sg = sgdf([sig("2026-12-02", _LSIG_AT, price=90.0, pnl=pnl)])
        v = x.validate_replay(None, sg, {"AAA": {_LS: {**e, "tier": x.NO_TIER}}}, {"AAA": raw},
                              as_of=date(2026, 12, 31))
        assert v["recall_n"] == 1 and v["late_logged_keys"] == [], pnl


def test_v_a_split_row_dated_the_session_with_a_drifted_pnl_is_counted():
    rows = (_BUY, (2, "AAA", "SPLIT", 20, 50.0, "2026-12-01T15:00:00Z"))    # 2-for-1 on t = 12-01
    raw = raw_frame(_SS, np.full(200, 52.0))
    j, _ = x.prepare_trades(trades(*rows))
    r = x.replay_close_tiers(j, "AAA", raw, _FLAT, checkpoint=_END)
    e = r[_LS]
    assert e["traded_on_t"] is True and e["avg"] == pytest.approx(50.0)
    assert e["avg_before_t"] == pytest.approx(100.0)
    # live stored a drifted avg (40): recorded +30% matches neither the split position (+4%) nor the
    # pre-split one (-48%), so the fault stays counted against the replay
    sg = sgdf([sig("2026-12-02", _LSIG_AT, price=52.0, pnl=30.0)])
    v = x.validate_replay(None, sg, {"AAA": {_LS: {**e, "tier": x.NO_TIER}}}, {"AAA": raw},
                          as_of=date(2026, 12, 31))
    assert v["recall_n"] == 1 and v["late_logged_keys"] == []
    assert v["late_logged_left_out"] == {"recorded_exit": 0, "validation_rows": 0}


def test_validation_lines_print_each_late_logged_key():
    v = _ll_validate(-2.8)
    lines = x.validation_lines(v)
    i = next(n for n, ln in enumerate(lines) if ln.startswith("  late-logged trades left out"))
    assert lines[i + 1] == f"    {'AAA':<7} {_LS}  late-logged (set aside)"
    assert "late-logged (set aside)" not in "\n".join(x.validation_lines(_ll_validate(-1.9)))
    two = {**v, "late_logged_keys": [("AAA", _LS), ("ZZZ", date(2026, 12, 2))]}
    tl = x.validation_lines(two)
    j = next(n for n, ln in enumerate(tl) if ln.startswith("  late-logged trades left out"))
    assert tl[j + 1] == "    AAA     2026-12-01  late-logged (set aside)"
    assert tl[j + 2] == "    ZZZ     2026-12-02  late-logged (set aside)"


# ── intraday flips, Q2 ───────────────────────────────────────────────────────

def test_intraday_flips_compare_with_both_premarket_brackets():
    cols = ["session_date", "price_session", "ticker", "source", "assessed", "tier"]
    P, SC = "cron_premarket", "cron_scan"
    rows = [
        # AAA 12-14: opening premarket (recorded 12-14) NONE, intraday EXIT, closing bracket (12-15, judges 12-14) NONE
        ("2026-12-14", "2026-12-11", "AAA", P, "true", "NONE"), ("2026-12-14", "2026-12-11", "AAA", SC, "true", "EXIT"),
        ("2026-12-15", "2026-12-14", "AAA", P, "true", "NONE"),
        # BBB 12-14: opening NONE, intraday NONE, closing EXIT -> the CLOSING bracket disagrees: a flip
        ("2026-12-14", "2026-12-11", "BBB", P, "true", "NONE"), ("2026-12-14", "2026-12-11", "BBB", SC, "true", "NONE"),
        ("2026-12-15", "2026-12-14", "BBB", P, "true", "EXIT"),
        # CCC 12-14: all agree on EXIT: touched, no flip
        ("2026-12-14", "2026-12-11", "CCC", P, "true", "EXIT"), ("2026-12-14", "2026-12-11", "CCC", SC, "true", "EXIT"),
        ("2026-12-15", "2026-12-14", "CCC", P, "true", "EXIT"),
        # DDD 12-14: no EXIT anywhere; an unassessed row never counts
        ("2026-12-14", "2026-12-11", "DDD", P, "true", "NONE"), ("2026-12-14", "2026-12-11", "DDD", SC, "false", "EXIT"),
        # EEE 12-16: intraday EXIT, only the opening bracket exists (no next-session read): one bracket
        ("2026-12-16", "2026-12-15", "EEE", P, "true", "NONE"), ("2026-12-16", "2026-12-15", "EEE", SC, "true", "EXIT"),
    ]
    out = x.intraday_flips(pd.DataFrame(rows, columns=cols), None, as_of=date(2026, 12, 31))
    # touched = every (name, session) with an assessed EXIT read recorded in it or a close-basis (closing
    # bracket) EXIT read OF it: AAA 12-14, BBB 12-14 + 12-15, CCC 12-11 + 12-14 + 12-15, EEE 12-16
    assert (out["touched"], out["flips"]) == (7, 3)             # AAA, BBB, EEE flip; CCC is clean
    assert (out["with_intraday"], out["both_brackets"]) == (4, 3)   # AAA BBB CCC EEE; EEE has one bracket
    assert out["line"] == ("observed in 3 of 7 EXIT-touched sessions; a lower bound \u2014 builds sample the day "
                           "at ~2\u20136 points; no continuous record exists.")
    # the as-of cut: the closing bracket recorded 12-15 does not exist at as_of 12-14 (BBB no longer flips)
    cut = x.intraday_flips(pd.DataFrame(rows, columns=cols), None, as_of=date(2026, 12, 14))
    assert cut["both_brackets"] == 0 and cut["flips"] == 1      # only AAA (opening NONE vs intraday EXIT)


def test_q2_rows_sale_on_the_action_session_of_a_recorded_episode():
    ss = sessions(date(2026, 12, 31), 80)
    raw = {"AAA": raw_frame(ss, np.full(80, 100.0))}
    adj = {"AAA": x.adjusted_prices(raw["AAA"], ss[-1])}
    spy = x.adjusted_prices(raw_frame(ss, np.full(80, 500.0)), ss[-1])
    s = date(2026, 12, 1)
    a = x.next_session(s)
    j, _ = x.prepare_trades(trades((1, "AAA", "BUY", 10, 90.0, "2026-11-02T15:00:00Z"),
                                   (2, "AAA", "SELL", 4, 99.0, f"{a}T15:00:00Z")))
    rec = [{"ticker": "AAA", "session": s, "source": ("sightings",), "era": None}]
    rows = x.q2_rows(j, rec, raw, adj, spy, {"AAA": {a: entry(_N)}}, date(2026, 12, 31))
    assert len(rows) == 1 and rows[0]["pct_sold"] == pytest.approx(40.0) and rows[0]["group"] == x.ONE_DAY
    assert rows[0]["fill_vs_close_pct"] == pytest.approx(-1.0) and rows[0]["alpha"][10] == pytest.approx(0.0)
    assert rows[0]["source"] == ("sightings",) and rows[0]["era"] is None
    # the quiet lookback: a recorded EXIT the session before means the later one does not start an episode
    prior = x.previous_trading_day(s)
    both = rec + [{"ticker": "AAA", "session": prior, "source": ("sightings",), "era": None}]
    assert x.q2_rows(j, both, raw, adj, spy, {}, date(2026, 12, 31)) == []
    assert "recorded by sightings" in "\n".join(x.q2_lines(rows))


def test_q2_recorded_is_the_plan_source_not_the_v_price_checked_subset():
    sg = sdf([sight(date(2026, 12, 1), "EXIT", price=1.0, basis="depth"),                    # off-price, still counts
              sight(date(2026, 12, 2), "EXIT", assessed="false"),                           # unassessed: no
              sight(date(2026, 12, 3), "NONE"),                                              # not EXIT: no
              sight(date(2026, 12, 4), "EXIT", source="cron_scan")])                        # not premarket: no
    sig_rows = sgdf([sig("2026-08-04", "2026-08-04 12:00:00+00", price=1.0),                 # pre-11-01 era, labelled
                     sig("2026-12-08", "2026-12-08 12:00:00+00", price=1.0),                 # pre-open, no price filter
                     sig("2026-12-09", "2026-12-09 15:00:00+00"),                            # after the open: no
                     sig("2026-07-20", "2026-07-20 12:00:00+00")])                           # before the window: no
    out = x.q2_recorded(sg, sig_rows, as_of=date(2026, 12, 31))
    got = {(r["ticker"], r["session"]): (r["source"], r["era"]) for r in out}
    assert got == {("AAA", date(2026, 12, 1)): (("sightings",), None),
                   ("AAA", date(2026, 8, 3)): (("exit_signals",), x.PRE_FINDING_29),
                   ("AAA", date(2026, 12, 7)): (("exit_signals",), None)}
    both = x.q2_recorded(sdf([sight(date(2026, 12, 7), "EXIT")]), sgdf([sig("2026-12-08", "2026-12-08 12:00:00+00")]),
                         as_of=date(2026, 12, 31))
    assert both[0]["source"] == ("exit_signals", "sightings") and both[0]["era"] is None
    cut = x.q2_recorded(sg, sig_rows, as_of=date(2026, 12, 1))       # the 12-01 sighting was recorded 12-02
    assert [(r["ticker"], r["session"]) for r in cut] == [("AAA", date(2026, 8, 3))]


# ── counted reads and lines ──────────────────────────────────────────────────

def test_validate_counted_read_rules():
    today = date(2027, 3, 31)
    assert x.validate_counted_read(None, today, False) is None
    assert "not a pre-set" in x.validate_counted_read(date(2027, 1, 13), today, False)
    assert "future" in x.validate_counted_read(date(2027, 6, 30), date(2027, 3, 31), False)
    assert x.validate_counted_read(date(2027, 1, 12), today, False) is None
    assert "needs --counted-read" in x.validate_counted_read(None, today, True)
    assert "decision read" in x.validate_counted_read(date(2027, 1, 12), today, True)
    assert x.validate_counted_read(date(2027, 2, 15), today, True) is None
    assert x.next_counted_read(date(2027, 1, 13)) == date(2027, 2, 15) and x.next_counted_read(date(2027, 7, 1)) is None


def test_population_and_run_kind():
    assert x.population_ok(None, None) and not x.population_ok(date(2026, 9, 1), None) and not x.population_ok(None, "AAA")
    assert x.run_kind(None) == "informational" and x.run_kind(date(2027, 1, 12)) == "counted read 2027-01-12"
    assert x.run_kind(date(2027, 2, 15), confirming=True).endswith("confirming")
    assert x.run_kind(None, validate_only=True) == "validate-only"


def test_header_and_tables_print_without_error():
    ep, r, px, spy = _world()
    eps = x.grade_episodes([ep], {"T": r}, {"T": px}, spy, _BASE[-1])
    head = x.header_lines(date(2027, 1, 12), counted_read=date(2027, 1, 12), checkpoint=date(2027, 1, 12),
                          coverage={"episodes": 1, "unpriced": 0, "censored": 0, "foreign": 0})
    assert "docs/plans/exit-signal-flicker.md" in head[1] and any("COUNTED" not in h for h in head)
    assert any(h.startswith("Coverage: episodes 1") for h in head)
    assert any("one-day" in ln for ln in x.table_lines(eps)) and any("Q1" in ln for ln in x.q1_lines(eps))
    assert x.q2_lines([])[0].startswith("Q2")
    res = x.verdict(uniform(8, 8, 5.0), uniform(8, 8, 5.0), _V_OK)
    assert any(ln.startswith("  C4") for ln in x.criteria_lines(res))


def test_sunset_b_that_is_not_a_confirming_read_cannot_license_a_change():
    prop = x.verdict(uniform(8, 8, 5.0), uniform(8, 8, 5.0), _V_OK)
    sunset = x.verdict_lines(prop, counted_read=x.SUNSET_READ, confirming=False, population=True)
    assert sunset[-1] == f"VERDICT (counted read 2027-06-30, close-basis): {x.PROPOSE}"     # the label is the plan's
    assert "needs the confirming read" not in sunset[0] and "next counted read" not in sunset[0]
    assert sunset[0] == ("No counted read is left after the 2027-06-30 sunset to confirm it, so under the "
                         "pre-registration it cannot license a change; whether to pre-register a new read is "
                         "the owner's call.")
    mid = x.verdict_lines(prop, counted_read=date(2027, 3, 31), confirming=False, population=True)
    assert "needs the confirming read" in mid[0]
    conf = x.verdict_lines(prop, counted_read=x.SUNSET_READ, confirming=True, population=True)
    assert "confirmed" in conf[0]


def test_figures_only_run_does_not_print_the_counts_only_if_line():
    cov = {"episodes": 1}
    fig = x.header_lines(date(2027, 1, 12), counted_read=date(2027, 1, 12), checkpoint=date(2027, 1, 12),
                         coverage=cov, population=False)
    text = "\n".join(fig)
    assert "This read counts only if" not in text and "INFORMATIONAL run" not in text
    assert "FIGURES ONLY run" in text and "no verdict" in text
    full = "\n".join(x.header_lines(date(2027, 1, 12), counted_read=date(2027, 1, 12), checkpoint=date(2027, 1, 12),
                                    coverage=cov, population=True))
    assert "This read counts only if" in full

"""R2-A A5/A6: every trade date a tax read takes is the ET calendar date of `traded_at`,
not the UTC date (a fill after 7 PM ET / 8 PM EDT is the next UTC day)."""
from datetime import date

import pandas as pd
import pytest

from stock_analyzer import tax_advisor as ta

pytestmark = pytest.mark.fast


def _df(rows):
    out = []
    for i, r in enumerate(rows, 1):
        out.append({"id": i, "ticker": "AAA", "action": r[0], "shares": r[2],
                    "traded_at": r[1], "price": 10.0, "trigger_type": r[3] if len(r) > 3 else None,
                    "realized_pnl": r[4] if len(r) > 4 else None})
    return pd.DataFrame(out)


# 2026-12-02T02:00:00Z is 21:00 ET on Tue 2026-12-01.
_LATE_WINTER = "2026-12-02T02:00:00+00:00"
# 2026-07-15T00:30:00Z is 20:30 EDT on Tue 2026-07-14.
_LATE_SUMMER = "2026-07-15T00:30:00+00:00"


@pytest.mark.parametrize("iso,expected", [
    (_LATE_WINTER, date(2026, 12, 1)),
    (_LATE_SUMMER, date(2026, 7, 14)),
    ("2026-12-02T15:00:00+00:00", date(2026, 12, 2)),     # 10:00 ET: same day
])
def test_earliest_buy_is_the_et_date(iso, expected):
    assert ta._earliest_buy("AAA", _df([("BUY", iso, 10)])) == expected


@pytest.mark.parametrize("iso,expected", [
    (_LATE_WINTER, date(2026, 12, 1)),
    (_LATE_SUMMER, date(2026, 7, 14)),
])
def test_open_lot_buy_date_is_the_et_date(iso, expected):
    lots = ta._build_open_lots("AAA", _df([("BUY", iso, 10)]), date(2027, 1, 20))
    assert lots[0]["buy_date"] == expected
    assert lots[0]["days_held"] == (date(2027, 1, 20) - expected).days


def test_a_split_seed_lot_is_dated_by_its_et_day():
    lots = ta._build_open_lots("AAA", _df([("SPLIT", _LATE_WINTER, 40)]), date(2026, 12, 10))
    assert lots[0]["buy_date"] == date(2026, 12, 1)


def test_holding_period_boundary_uses_the_et_buy_day():
    # Bought 21:00 ET Mon 2025-12-01 (= 2025-12-02T02:00Z). The ET buy day is 2025-12-01, so
    # on 2026-12-02 it has been held 366 days: long-term. The UTC day (12-02) would say 365.
    df = _df([("BUY", "2025-12-02T02:00:00+00:00", 10)])
    hp = ta.holding_period_status("AAA", df, today=date(2026, 12, 2))
    assert hp["gain_type"] == "LTCG" and hp["days_held"] == 366 and hp["acq_date"] == "2025-12-01"
    hp2 = ta.holding_period_status("AAA", df, today=date(2026, 12, 1))
    assert hp2["gain_type"] == "STCG" and hp2["days_held"] == 365


def test_wash_sale_risk_reports_the_et_date_of_the_recent_buy():
    df = _df([("BUY", _LATE_WINTER, 10)])
    r = ta.wash_sale_risk("AAA", df, today=date(2026, 12, 3))
    assert r["recent_buy_date"] == "2026-12-01" and r["days_ago"] == 2


def test_wash_sale_after_harvest_rebuy_date_is_the_et_date():
    df = _df([("BUY", _LATE_WINTER, 10)])
    r = ta.wash_sale_violation_after_harvest("AAA", date(2026, 11, 30), df, today=date(2026, 12, 5))
    assert r["status"] == "violation" and r["rebuy_date"] == "2026-12-01" and r["days_after"] == 1


def test_harvest_sale_date_is_the_et_date():
    # BUY long ago, then a TAX_HARVEST loss SELL at 21:00 ET Tue 2026-12-01 (02:00Z 12-02).
    df = _df([("BUY", "2024-01-05T15:00:00+00:00", 10),
              ("SELL", _LATE_WINTER, 10, "TAX_HARVEST", -50.0)])
    out = ta.harvest_outcomes_summary(df)
    assert out["since_date"] == "2026-12-01" and out["n_events"] == 1
    # Gain type is read from the ET buy day: bought 21:00 ET Mon 2025-12-01 (02:00Z 12-02), sold
    # Wed 2026-12-02 = 366 days by the ET day -> long-term rate; the UTC day (365) would be short-term.
    from stock_analyzer.constants import TAX_RATE_LONG_TERM, TAX_RATE_SHORT_TERM
    df2 = _df([("BUY", "2025-12-02T02:00:00+00:00", 10),
               ("SELL", "2026-12-02T15:00:00+00:00", 10, "TAX_HARVEST", -50.0)])
    out2 = ta.harvest_outcomes_summary(df2)
    assert out2["since_date"] == "2026-12-02"
    assert out2["estimated_tax_saved"] == round(50.0 * TAX_RATE_LONG_TERM, 2)
    # one day earlier the same lot is still short-term
    df3 = _df([("BUY", "2025-12-02T02:00:00+00:00", 10),
               ("SELL", "2026-12-01T15:00:00+00:00", 10, "TAX_HARVEST", -50.0)])
    assert ta.harvest_outcomes_summary(df3)["estimated_tax_saved"] == round(50.0 * TAX_RATE_SHORT_TERM, 2)


# -- A5: the bundle cache's stored time keeps its time, and every printer reads the ET date --

class _Resp:
    def __init__(self, data):
        self.data = data


class _Chain:
    def __init__(self, rows):
        self._rows = rows

    def table(self, *_a, **_k): return self
    def select(self, *_a, **_k): return self
    def eq(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self
    def execute(self): return _Resp(self._rows)


def _cache_row(fetched_at):
    hist = pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-01", "2026-12-02"]))
    return {"history_json": hist.to_json(orient="split"), "info": {}, "fetched_at": fetched_at}


def test_load_bundle_cache_returns_the_full_stored_timestamp(monkeypatch):
    from datetime import datetime, timezone
    from stock_analyzer import db
    stored = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(db, "has_db", lambda: True)
    monkeypatch.setattr(db, "_client", lambda: _Chain([_cache_row(stored.isoformat())]))
    out = db.load_bundle_cache("AAA", 7)
    assert out is not None
    # a full, aware timestamp: not the bare UTC date the 7 PM ET evening copy would mis-date
    got = pd.Timestamp(out["fetched_at"])
    assert got.tzinfo is not None and got == pd.Timestamp(stored)
    assert len(out["fetched_at"]) > 10


@pytest.mark.parametrize("stored,et_day", [
    ("2026-12-02T02:00:00+00:00", "2026-12-01"),   # saved 21:00 ET Dec 1
    ("2026-07-15T00:30:00+00:00", "2026-07-14"),   # saved 20:30 EDT Jul 14
    ("2026-12-02T15:00:00+00:00", "2026-12-02"),
])
def test_bundle_loader_prints_the_et_day_of_a_saved_copy(monkeypatch, stored, et_day):
    from tests import test_bundle_loader_pt_choice as t
    from stock_analyzer import bundle_loader
    info = {"sector": ""}
    monkeypatch.setattr(bundle_loader, "db", t._db(
        pd.DataFrame(), bundle_cache={
            "bundle": {"history": t._price_df(), "info": info, "news": [],
                       "earnings": {}, "revisions": {}},
            "fetched_at": stored}))

    def _boom(tk, p):
        raise RuntimeError("provider down")
    monkeypatch.setattr(bundle_loader, "fetch_ticker_bundle", _boom)
    out = bundle_loader.load_bundle("TESTX")
    assert out["stale_as_of"] == et_day


def test_bundle_loader_never_loses_the_stale_flag_on_an_unparseable_stamp(monkeypatch):
    from tests import test_bundle_loader_pt_choice as t
    from stock_analyzer import bundle_loader
    monkeypatch.setattr(bundle_loader, "db", t._db(
        pd.DataFrame(), bundle_cache={
            "bundle": {"history": t._price_df(), "info": {"sector": ""}, "news": [],
                       "earnings": {}, "revisions": {}},
            "fetched_at": "garbage"}))
    monkeypatch.setattr(bundle_loader, "fetch_ticker_bundle",
                        lambda tk, p: (_ for _ in ()).throw(RuntimeError("down")))
    out = bundle_loader.load_bundle("TESTX")
    assert out["stale_as_of"] is not None      # a served-from-cache bundle is never read as fresh

"""TypedFillReanchoredNextDay: `trade_time.normalize_traded_at` must never re-anchor a
row whose fill time the owner TYPED (`fill_time_typed is True`).

The re-anchor repairs an import's bare date that Postgres cast to midnight UTC. A typed
after-hours fill at 19:00 ET in winter (20:00 ET in summer) is ALSO exactly 00:00:00Z.
When that hand entry is linked to a Robinhood fill (C2b sets `broker_txn_id`, which is
import provenance), the loader used to rewrite it to 16:00 ET on the NEXT ET day and
mark it "placeholder". Only the typed-time hand entry writes `fill_time_typed = True`
(every import / broker writer stores False), so this never touches an import repair.
"""
import pandas as pd

from stock_analyzer.trade_time import normalize_traded_at

EST_19 = "2026-12-23T19:00:00-05:00"     # 2026-12-24T00:00:00Z
EDT_20 = "2026-07-15T20:00:00-04:00"     # 2026-07-16T00:00:00Z


def _row(ts, typed, broker="rh-123", notes="bought the dip"):
    return pd.DataFrame([{"traded_at": ts, "fill_time_typed": typed,
                          "notes": notes, "broker_txn_id": broker}])


def _read(df):
    out = normalize_traded_at(df)
    ts = pd.to_datetime(out["traded_at"].iloc[0], utc=True)
    return ts, out["traded_at_time_kind"].iloc[0], bool(out["traded_at_time_known"].iloc[0])


def test_typed_19_est_linked_keeps_its_time_and_kind():
    ts, kind, known = _read(_row(EST_19, True))
    assert ts == pd.Timestamp("2026-12-24T00:00:00Z")
    assert kind == "fill" and known is True


def test_typed_20_edt_linked_keeps_its_time_and_kind():
    ts, kind, known = _read(_row(EDT_20, True))
    assert ts == pd.Timestamp("2026-07-16T00:00:00Z")
    assert kind == "fill" and known is True


def test_import_midnight_bare_date_still_reanchored():
    # The repair this function exists for: an import's bare date (fill_time_typed False).
    ts, kind, known = _read(_row("2026-12-23T00:00:00+00:00", False))
    assert ts == pd.Timestamp("2026-12-23T21:00:00Z")      # 16:00 EST on its own date
    assert kind == "placeholder" and known is False


def test_import_midnight_legacy_null_typed_still_reanchored():
    ts, kind, known = _read(_row("2026-12-23T00:00:00+00:00", None))
    assert ts == pd.Timestamp("2026-12-23T21:00:00Z")
    assert kind == "placeholder" and known is False


def test_import_note_marker_typed_true_not_reanchored():
    # Provenance by note marker instead of broker id: the typed flag still wins.
    from stock_analyzer.trade_time import _IMPORT_NOTE_MARKERS_LOWER
    marker = sorted(_IMPORT_NOTE_MARKERS_LOWER)[0]
    ts, kind, _ = _read(_row(EST_19, True, broker=None, notes=marker))
    assert ts == pd.Timestamp("2026-12-24T00:00:00Z") and kind == "fill"


def test_mixed_frame_only_untyped_import_row_touched():
    df = pd.concat([_row(EST_19, True), _row("2026-12-22T00:00:00+00:00", False)],
                   ignore_index=True)
    out = normalize_traded_at(df)
    got = pd.to_datetime(out["traded_at"], utc=True, format="ISO8601").tolist()
    assert got == [pd.Timestamp("2026-12-24T00:00:00Z"), pd.Timestamp("2026-12-22T21:00:00Z")]
    assert out["traded_at_time_known"].tolist() == [True, False]
    assert out["traded_at_time_kind"].tolist() == ["fill", "placeholder"]

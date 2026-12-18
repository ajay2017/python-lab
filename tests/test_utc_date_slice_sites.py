"""R2-B: stored UTC timestamps shown as ET dates (B1), account date-widget defaults
(B2), the My Edge SPY window (B3), and the dock / debrief wiring (B4, B5) in app.py.

No test imports app.py, so the app.py legs are source-text pins on BOTH ends: the field
name and the helper call."""
import re
from pathlib import Path

import pytest

from stock_analyzer.report_labels import stamp_et_date

pytestmark = pytest.mark.fast
_SRC = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")


# ── helper contract ───────────────────────────────────────────────────────────
def test_winter_evening_stamp_is_the_et_day_not_the_utc_day():
    # 21:00 EST Tue 12-01 = 02:00 UTC Wed 12-02.
    assert stamp_et_date("2026-12-02T02:00:00+00:00") == "2026-12-01"


def test_summer_stamp_after_8pm_edt():
    assert stamp_et_date("2026-07-15T00:30:00Z") == "2026-07-14"


def test_daytime_stamp_keeps_its_date():
    assert stamp_et_date("2026-12-02T15:00:00+00:00") == "2026-12-02"


def test_dst_change_day_stamps():
    # Spring forward Sun 2027-03-14: 04:30 UTC is 23:30 EST on Sat 03-13.
    assert stamp_et_date("2027-03-14T04:30:00+00:00") == "2027-03-13"
    # Fall back Sun 2026-11-01: 05:30 UTC is 01:30 EDT, still Sun 11-01 ET.
    assert stamp_et_date("2026-11-01T05:30:00+00:00") == "2026-11-01"


def test_naive_stamp_is_read_as_utc():
    assert stamp_et_date("2026-12-02T02:00:00") == "2026-12-01"


def test_bare_date_passes_through():
    import datetime as dt
    assert stamp_et_date("2026-12-02") == "2026-12-02"
    assert stamp_et_date(dt.date(2026, 12, 2)) == "2026-12-02"


def test_none_and_garbage_use_the_fallback():
    assert stamp_et_date(None) == ""
    assert stamp_et_date(None, "n/a") == "n/a"
    assert stamp_et_date("not a date", "n/a") == "n/a"
    assert stamp_et_date(float("nan"), "n/a") == "n/a"


def test_pandas_timestamp_and_nat():
    import pandas as pd
    assert stamp_et_date(pd.Timestamp("2026-12-02T02:00:00+00:00")) == "2026-12-01"
    assert stamp_et_date(pd.NaT, "n/a") == "n/a"


# ── B1: the fixed app.py sites no longer slice the UTC string ─────────────────
@pytest.mark.parametrize("field", ["reviewed_at", "set_at", "updated_at"])
def test_no_timestamp_field_is_sliced_to_ten_chars(field):
    pat = re.compile(r"\[:10\]")
    for i, line in enumerate(_SRC.splitlines(), 1):
        if field in line and pat.search(line):
            pytest.fail(f"app.py:{i} still slices {field} with [:10]: {line.strip()}")


@pytest.mark.parametrize("needle", [
    '_stamp_et_date(_ms_for_item.get("set_at"))',
    '_stamp_et_date(_sca_rv.get("reviewed_at"))',
    "_stamp_et_date(_tc_f1['reviewed_at'])",
    "_stamp_et_date(_tc_prev_row.get('reviewed_at'))",
    "_stamp_et_date(_tc_curr_row.get('reviewed_at'))",
])
def test_fixed_sites_call_the_helper(needle):
    assert _SRC.count(needle) == 1


def test_ai_insights_review_day_uses_the_helper_at_both_sites():
    # The AI Insights card chip, plus (N1 C2b, 2026-12-18) the read-only "latest saved
    # review (couldn't check it was written for this holding)" caption.
    assert _SRC.count("_stamp_et_date(_rev_at)") == 2


def test_cash_as_of_uses_the_helper_at_both_sites():
    assert _SRC.count("Cash as of {_stamp_et_date(_acct['updated_at'])}") == 2


def test_helper_is_imported_at_module_level():
    assert "from stock_analyzer.report_labels import stamp_et_date as _stamp_et_date" in _SRC


# ── B2: account deposit / withdrawal and baseline date defaults ───────────────
def test_account_date_widgets_default_to_today_et():
    assert 'value=_today_et(), key="_acct_bdate"' in _SRC
    assert 'value=_today_et(), key="_acct_fdate"' in _SRC
    assert 'value=date.today(), key="_acct_bdate"' not in _SRC
    assert 'value=date.today(), key="_acct_fdate"' not in _SRC


# ── B3: My Edge Self vs Engine SPY window ─────────────────────────────────────
def test_my_edge_self_vs_engine_reads_two_years_of_spy():
    i = _SRC.index("_stv_spy_hist = _cached_spy(")
    assert _SRC[i:i + 60].startswith('_stv_spy_hist = _cached_spy("2y")')


# ── B4 / B5: wiring ───────────────────────────────────────────────────────────
def test_debrief_reads_the_pure_mode_and_not_a_hard_clock_literal():
    assert "_session_labels.debrief_mode(_ed_now_et)" in _SRC
    assert "_ed_hour" not in _SRC
    assert "15.5 - " not in _SRC
    assert "_session_labels.debrief_mode_text(_ed_mode, _ed_now_str)" in _SRC
    assert "Market closes at 4:00 PM ET" not in _SRC
    assert "unlocks at 3:30 PM ET" not in _SRC


def test_dock_footer_names_the_session_outside_hours():
    assert "_session_labels.tile_session_label(_now_et())" in _SRC
    assert "_session_labels.moves_basis_text(_tile_sess)" in _SRC


# ── follow-up: aliased today() date-of-record defaults / ET-day comparisons ───────
@pytest.mark.parametrize("alias", ["_dt_date", "_oc_date", "_etb_date"])
def test_no_aliased_date_today_left_in_app(alias):
    assert f"{alias}.today()" not in _SRC


@pytest.mark.parametrize("needle", [
    '(_today_et() - _oc_td(days=90)).isoformat()',
    "_oc_matched, _oc_prices or None, _today_et(), min_days=5",
    "_etb_matched, _etb_prices or None, _today_et()",
    'value=_today_et(),\n                    key="_ep_article_date"',
    'value=_today_et(),\n                    key="_er_report_date"',
])
def test_fixed_today_sites_use_today_et(needle):
    assert needle in _SRC


def test_only_the_news_cache_key_still_uses_a_naive_today():
    # A per-day LLM-rescore cache key, not a date of record: left on purpose.
    assert len(re.findall(r"[A-Za-z_]*date[.]today[(][)]", _SRC)) == 1


# ── follow-up: Engine Track Record card and Rec History share the 2y SPY window ──
def test_engine_track_record_card_reads_two_years_of_spy():
    i = _SRC.index("_etr_spy_hist = _cached_spy(")
    assert _SRC[i:i + 40].startswith('_etr_spy_hist = _cached_spy("2y")')


def test_rec_history_page_matches_the_card_window():
    i = _SRC.index("_rh_spy_hist = _cached_spy(")
    assert _SRC[i:i + 40].startswith('_rh_spy_hist = _cached_spy("2y")')

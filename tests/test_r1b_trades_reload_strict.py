"""R1-B B3 (TradesReloadLenient): post-write journal reloads read strictly.

`st.session_state.trades_df = db.load_trades()` collapsed a failed read to an empty frame and
never set `_db_load_failure`, so the journal looked empty with no banner. Every site now calls
`_reload_trades_after_write()`.
"""
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parent.parent
_SRC = (ROOT / "app.py").read_text(encoding="utf-8")


def _helper_src() -> str:
    # Text slice (no ast.parse of the 3 MB app.py: the commit hook's timeout budget).
    i = _SRC.index("def _reload_trades_after_write() -> None:")
    j = _SRC.index("\ndef ", i + 10)
    return _SRC[i:j]


def test_no_lenient_trades_df_assignment_remains():
    assert not re.search(r"session_state\.trades_df\s*=\s*\w*\.?load_trades\(\)", _SRC)
    assert not re.search(r"session_state\.trades_df\s*=\s*_ai_db\.load_trades\(\)", _SRC)


def test_ten_sites_call_the_helper():
    # three trade-journal write sites + the thesis-save reload + (R6 C7) the
    # already-logged close in _tj_close_already_logged; R7 C8 brings it to ten: the
    # SPLIT row saved at Apply (now outside the save's try), its Home retry, and the
    # realized-P&L correction loops (Apply rebuild, trade delete, broker / CSV import,
    # RH text import; RebuildStaleTradesFrame)
    assert len(re.findall(r"^\s+_reload_trades_after_write\(\)\s*$", _SRC, re.M)) == 10


def test_helper_reads_strictly_and_records_the_failure():
    h = _helper_src()
    assert "db.load_trades_or_none()" in h
    assert "db.classify_load_result(" in h
    assert "pd.DataFrame(columns=db._TRADE_COLS)" in h
    assert 'st.session_state["_db_load_failure"]' in h
    # the retry block only runs while db_loaded is False
    assert "st.session_state.db_loaded = False" in h


def test_helper_passes_none_as_the_trades_result():
    h = _helper_src()
    assert re.search(r"classify_load_result\(_h, _w, None, time\.time\(\)\)", h)


def test_helper_has_no_lenient_read():
    assert not re.search(r"=\s*db\.load_trades\(\)", _helper_src())


class _State(dict):
    """dict with attribute access, like st.session_state."""
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e

    def __setattr__(self, k, v):
        self[k] = v


def _run_helper(monkeypatch_db, state):
    """Exec the helper's source against a fake `st` / `db` so each branch is driven."""
    import time
    import pandas as pd
    from types import SimpleNamespace
    ns = {"st": SimpleNamespace(session_state=state), "db": monkeypatch_db, "pd": pd, "time": time}
    exec(_helper_src(), ns)
    ns["_reload_trades_after_write"]()


def test_helper_branches_with_fakes():
    import pandas as pd
    from types import SimpleNamespace
    from stock_analyzer import db as real_db

    frame = pd.DataFrame([{"ticker": "AAA"}])
    ok = SimpleNamespace(load_trades_or_none=lambda: frame,
                         classify_load_result=real_db.classify_load_result,
                         _TRADE_COLS=real_db._TRADE_COLS, _HOLDINGS_COLS=real_db._HOLDINGS_COLS)
    st1 = _State(holdings_df=pd.DataFrame(columns=real_db._HOLDINGS_COLS), watchlist=["AAA"], db_loaded=True)
    _run_helper(ok, st1)
    assert st1["trades_df"] is frame
    assert "_db_load_failure" not in st1 and st1["db_loaded"] is True

    empty = pd.DataFrame(columns=real_db._TRADE_COLS)
    ok_empty = SimpleNamespace(load_trades_or_none=lambda: empty,
                               classify_load_result=real_db.classify_load_result,
                               _TRADE_COLS=real_db._TRADE_COLS, _HOLDINGS_COLS=real_db._HOLDINGS_COLS)
    st2 = _State(holdings_df=pd.DataFrame(columns=real_db._HOLDINGS_COLS), watchlist=[], db_loaded=True)
    _run_helper(ok_empty, st2)
    assert st2["trades_df"] is empty and "_db_load_failure" not in st2  # genuinely empty != failed

    bad = SimpleNamespace(load_trades_or_none=lambda: None,
                          classify_load_result=real_db.classify_load_result,
                          _TRADE_COLS=real_db._TRADE_COLS, _HOLDINGS_COLS=real_db._HOLDINGS_COLS)
    st3 = _State(holdings_df=pd.DataFrame(columns=real_db._HOLDINGS_COLS), watchlist=["AAA"], db_loaded=True)
    _run_helper(bad, st3)
    assert list(st3["trades_df"].columns) == list(real_db._TRADE_COLS) and st3["trades_df"].empty
    rec = st3["_db_load_failure"]
    assert rec["scope"] == "partial" and rec["detail"] == "could not read: trade history"
    assert st3["db_loaded"] is False

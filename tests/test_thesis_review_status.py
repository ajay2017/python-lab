import ast
import pathlib

import pandas as pd

from stock_analyzer import thesis_review_status as trs
from tests._ast_cache import parse_file_cached


def _df(rows):
    return pd.DataFrame(rows, columns=["ticker", "status", "reviewed_at"])


def test_none_stays_none():
    assert trs.broken_tickers(None) is None
    assert trs.held_summary(None, {"AAA"}) is None


def test_empty_df():
    e = _df([])
    assert trs.broken_tickers(e) == set()
    assert trs.held_summary(e, {"AAA"}) == {
        "n_reviewed": 0, "n_weakening": 0, "n_broken": 0, "bad_names": [],
        "bad_labels": [], "oldest_reviewed": None,
        "no_review_this_holding": []}   # N1 C2b: additive key, [] without raw_df


def test_latest_review_wins():
    df = _df([
        ("AAA", "BROKEN", "2026-10-01"), ("AAA", "INTACT", "2026-10-10"),
        ("BBB", "INTACT", "2026-10-01"), ("BBB", "BROKEN", "2026-10-10"),
    ])
    assert trs.broken_tickers(df) == {"BBB"}


def test_lowercase_ticker_upper_cased():
    df = _df([("aaa", "BROKEN", "2026-10-10")])
    assert trs.broken_tickers(df) == {"AAA"}


def test_held_filter_excludes_unheld():
    df = _df([("AAA", "BROKEN", "2026-10-10"), ("ZZZ", "BROKEN", "2026-10-10")])
    s = trs.held_summary(df, ["aaa"])
    assert s["n_reviewed"] == 1 and s["n_broken"] == 1
    assert s["bad_names"] == ["AAA"]


def test_bad_names_broken_before_weakening():
    df = _df([
        ("WWW", "WEAKENING", "2026-10-12"), ("BBB", "BROKEN", "2026-10-10"),
        ("III", "INTACT", "2026-10-11"),
    ])
    s = trs.held_summary(df, {"WWW", "BBB", "III"})
    assert s["bad_names"] == ["BBB", "WWW"]
    assert (s["n_reviewed"], s["n_weakening"], s["n_broken"]) == (3, 1, 1)


def test_act_today_note():
    assert trs.act_today_note(None, 2) == trs.UNCHECKED_ACT_NOTE
    assert trs.act_today_note(None, 0) is None
    assert trs.act_today_note(set(), 2) is None


def test_awareness_note_fires_only_when_act_empty_and_aware_present():
    assert trs.awareness_note(None, 0, 3) == trs.UNCHECKED_ACT_NOTE
    assert trs.awareness_note(None, 2, 3) is None
    assert trs.awareness_note(None, 1, 0) is None
    assert trs.awareness_note(set(), 0, 3) is None
    assert trs.awareness_note({"AAA"}, 0, 3) is None
    assert trs.awareness_note(None, 0, 0) is None


def test_act_and_awareness_notes_fire_exactly_once_when_offline():
    # Once-per-page promise: never both; one fires iff offline and any card shows.
    for broken in (None, set(), {"A"}):
        for n_act in (0, 1):
            for n_aware in (0, 1):
                act = trs.act_today_note(broken, n_act)
                aw = trs.awareness_note(broken, n_act, n_aware)
                assert not (act and aw)
                assert bool(act or aw) == (broken is None and n_act + n_aware > 0)


def test_debrief_broken_three_state():
    assert trs.debrief_broken(None, {"AAA"}) is None
    assert trs.debrief_broken(_df([]), {"AAA"}) == []


def test_debrief_broken_uses_latest_review_only():
    df = _df([
        ("AAA", "BROKEN", "2026-10-01"), ("AAA", "INTACT", "2026-10-10"),
        ("BBB", "INTACT", "2026-10-01"), ("BBB", "BROKEN", "2026-10-10"),
    ])
    assert trs.debrief_broken(df, None) == ["BBB"]


def test_debrief_broken_excludes_sold_names_when_held_given():
    df = _df([("AAA", "BROKEN", "2026-10-01"), ("BBB", "BROKEN", "2026-10-01")])
    assert trs.debrief_broken(df, {"BBB"}) == ["BBB"]
    assert trs.debrief_broken(df, set()) == []


def test_debrief_broken_held_none_means_no_filter_and_sorted():
    df = _df([("ZZZ", "BROKEN", "2026-10-01"), ("AAA", "BROKEN", "2026-10-01")])
    assert trs.debrief_broken(df, None) == ["AAA", "ZZZ"]


def test_debrief_broken_mixed_case_tickers():
    df = _df([("aaa", "BROKEN", "2026-10-01"), ("AAA", "INTACT", "2026-10-10"),
              ("bbb", "BROKEN", "2026-10-01")])
    assert trs.debrief_broken(df, ["Bbb", "aaa"]) == ["BBB"]


def test_debrief_broken_missing_status_column_is_unchecked():
    df = pd.DataFrame([{"ticker": "AAA", "reviewed_at": "2026-08-01"}])
    assert trs.debrief_broken(df, {"AAA"}) is None


# ── R3 C5 ThesisPartialDropStale: the review date is shown ───────────────────

def test_review_day_label_prior_et_day():
    # 04:30 UTC on Nov 23 is 23:30 ET on Nov 22
    assert trs.review_day_label("2026-11-23T04:30:00+00:00") == "Nov 22"


def test_review_day_label_naive_is_utc():
    assert trs.review_day_label("2026-11-23 15:00:00") == "Nov 23"


def test_review_day_label_unreadable_is_none():
    assert trs.review_day_label(None) is None
    assert trs.review_day_label("junk") is None


def test_review_day_label_no_zero_padding():
    assert trs.review_day_label("2026-12-05 15:00:00") == "Dec 5"
    assert trs.review_day_label("2026-12-15 15:00:00") == "Dec 15"


def test_held_summary_bad_labels_parallel_to_bad_names():
    df = _df([
        ("WWW", "WEAKENING", "2026-10-12 15:00:00"),
        ("BBB", "BROKEN", "2026-10-05 15:00:00"),
        ("III", "INTACT", "2026-10-11 15:00:00"),
    ])
    s = trs.held_summary(df, {"WWW", "BBB", "III"})
    assert s["bad_names"] == ["BBB", "WWW"]
    assert s["bad_labels"] == ["BBB (reviewed Oct 5)", "WWW (reviewed Oct 12)"]
    assert len(s["bad_labels"]) == len(s["bad_names"])


def test_held_summary_bad_label_bare_ticker_when_date_unreadable():
    df = _df([("BBB", "BROKEN", "junk")])
    s = trs.held_summary(df, {"BBB"})
    assert s["bad_labels"] == ["BBB"]


def test_held_summary_oldest_reviewed_is_oldest_latest_review_of_held_only():
    df = _df([
        ("AAA", "INTACT", "2026-09-01 15:00:00"),   # superseded by the next row
        ("AAA", "INTACT", "2026-10-10 15:00:00"),
        ("BBB", "INTACT", "2026-10-03 15:00:00"),   # oldest latest-review among held
        ("ZZZ", "INTACT", "2026-08-01 15:00:00"),   # not held: ignored
    ])
    s = trs.held_summary(df, {"AAA", "BBB"})
    assert s["oldest_reviewed"] == "Oct 3"
    assert s["bad_names"] == [] and s["bad_labels"] == []


def test_held_summary_oldest_reviewed_none_when_no_held_review():
    df = _df([("ZZZ", "INTACT", "2026-08-01 15:00:00")])
    s = trs.held_summary(df, {"AAA"})
    assert s["n_reviewed"] == 0 and s["oldest_reviewed"] is None


def test_held_summary_existing_keys_unchanged():
    df = _df([("BBB", "BROKEN", "2026-10-10 15:00:00"),
              ("WWW", "WEAKENING", "2026-10-10 15:00:00")])
    s = trs.held_summary(df, {"BBB", "WWW"})
    assert (s["n_reviewed"], s["n_weakening"], s["n_broken"]) == (2, 1, 1)
    assert s["bad_names"] == ["BBB", "WWW"]


def test_broken_review_days_three_states():
    assert trs.broken_review_days(None) is None
    assert trs.broken_review_days(_df([])) == {}
    df = _df([("aaa", "BROKEN", "2026-11-23T04:30:00+00:00"),
              ("BBB", "INTACT", "2026-11-23 15:00:00")])
    assert trs.broken_review_days(df) == {"AAA": "Nov 22"}


def test_broken_review_days_latest_review_only():
    df = _df([("AAA", "BROKEN", "2026-10-01 15:00:00"),
              ("AAA", "INTACT", "2026-10-10 15:00:00")])
    assert trs.broken_review_days(df) == {}
    assert trs.broken_tickers(df) == set()


def test_broken_review_days_keys_match_broken_tickers():
    df = _df([("AAA", "BROKEN", "2026-10-01 15:00:00"),
              ("BBB", "BROKEN", "junk"),
              ("CCC", "INTACT", "2026-10-01 15:00:00")])
    days = trs.broken_review_days(df)
    assert set(days) == trs.broken_tickers(df)
    assert days["BBB"] is None


# ── app.py wiring pins (no test imports app.py) ──────────────────────────────

_APP_PATH = pathlib.Path(__file__).resolve().parent.parent / "app.py"
_APP = _APP_PATH.read_text(encoding="utf-8")


def test_app_summary_card_names_line_reads_bad_labels():
    i = _APP.index("elif _sm_bad_names:")
    seg = _APP[i:i + 1800]
    assert "' · '.join(_sm_bad_labels[:4])" in seg
    assert "' · '.join(_sm_bad_names[:4])" not in seg
    assert "len(_sm_bad_labels) > 4" in seg
    assert '_sm_th_vals.get("bad_labels"' in _APP
    # the held-over caption shows on both branches
    assert seg.count("_sm_th_caption") >= 1
    assert _APP.count("held name(s) reviewed") == 1   # one caption builder, not two


def test_app_brief_button_label_uses_broken_thesis_days():
    i = _APP.index('"🔴 Thesis broken')
    seg = _APP[i - 400:i + 300]
    assert "_broken_thesis_days" in _APP[i - 900:i]
    assert "(reviewed " in seg
    assert "key=f\"_db_act_ainote_{_db_ticker}_{_db_item['action'][:10]}\"" in seg
    assert '_get_or_offline(st.session_state, "_broken_thesis_days")' in _APP


def _calls_in_load_block():
    tree = parse_file_cached(_APP_PATH)
    found = {}
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "thesis_review_status"
                and n.func.attr in ("broken_tickers", "broken_review_days")
                and len(n.args) == 1):
            found.setdefault(n.func.attr, []).append(ast.dump(n.args[0]))
    return found


def test_app_broken_tickers_and_days_fed_the_same_local_one_db_read():
    found = _calls_in_load_block()
    assert len(found.get("broken_tickers", [])) == 1
    assert len(found.get("broken_review_days", [])) == 1
    assert found["broken_tickers"] == found["broken_review_days"]
    # the shared argument is a plain local, not a second db.load_... call
    assert "load_thesis_reviews_or_none" not in found["broken_tickers"][0]
    assert _APP.count("db.load_thesis_reviews_or_none()") >= 1
    i = _APP.index("thesis_review_status.broken_tickers(")
    assert "db.load_thesis_reviews_or_none()" in _APP[i - 500:i]

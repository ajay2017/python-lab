"""R7 C2: the EOD pullback email keeps its "~N% today" book line on a night when some
held name had no live closing price, and says what the figure was measured on
(owner Q12, 2026-12-12: keep the line and add a caveat; never withhold it).

`pullback_book.state` decides whether a caveat is due; `notify.render_pullback_email`
words it; `cron_runner._run_eod` passes the same facts `_partial_outage` already uses.
"""
import ast
import datetime
import pathlib

import pytest

import cron_runner as cr
from stock_analyzer import notify, pullback_book
from tests.test_cron_eod_write_failure_propagation import _patch_defaults, _payload

BUILT = "2026-12-14 17:30:00"
PB = {"index_pct": -2.5, "book_implied_pct": -3.0, "mult": 1.2,
      "severity": "moderate", "exposed": ["AAPL", "NVDA"]}
NOW = datetime.datetime(2026, 12, 14, 17, 30)

MEASURED = "Measured on {m} of {n} holdings; {names} had no live closing price."
APPROX = ("Tonight's prices couldn't be confirmed for every holding, "
          "so treat this figure as approximate.")


# ── pullback_book.state ──────────────────────────────────────────────────────

def test_full_night_has_no_caveat():
    s = pullback_book.state(held=["AAPL", "MSFT"], unpriced=[], coverage_unverified=False)
    assert s == {"caveat": False, "names": [], "saved": [], "n_measured": 2,
                 "n_held": 2, "unverified": False}


def test_one_unpriced_name():
    s = pullback_book.state(held=["AAPL", "MSFT", "NVDA"], unpriced=["MSFT"],
                            coverage_unverified=False)
    assert s["caveat"] is True and s["unverified"] is False
    assert s["names"] == ["MSFT"] and s["n_held"] == 3 and s["n_measured"] == 2


def test_two_no_price_names_sorted_and_normalised():
    s = pullback_book.state(held=["aapl", "MSFT", " nvda ", "TSLA"],
                            unpriced=["nvda", "MSFT"], coverage_unverified=False)
    assert s["names"] == ["MSFT", "NVDA"]
    assert s["n_held"] == 4 and s["n_measured"] == 2


def test_duplicate_held_rows_count_once():
    s = pullback_book.state(held=["AAPL", "AAPL", "MSFT"], unpriced=["MSFT"],
                            coverage_unverified=False)
    assert (s["n_held"], s["n_measured"]) == (2, 1)


def test_unpriced_none_is_unverified():
    s = pullback_book.state(held=None, unpriced=None, coverage_unverified=False)
    assert s["caveat"] is True and s["unverified"] is True
    assert s["names"] == [] and s["n_held"] is None and s["n_measured"] is None


def test_coverage_unverified_alone_is_a_caveat():
    s = pullback_book.state(held=["AAPL"], unpriced=[], coverage_unverified=True)
    assert s["caveat"] is True and s["unverified"] is True
    assert s["n_held"] == 1 and s["n_measured"] == 1


def test_saved_copy_name_is_inside_the_figure_not_unmeasured():
    # a saved-copy (eod_withheld) name has a port_df price: it is in the figure
    s = pullback_book.state(held=["AAPL", "MSFT"], unpriced=[], saved_copy=["aapl"],
                            coverage_unverified=False)
    assert s["caveat"] is True and s["unverified"] is False
    assert s["names"] == [] and s["saved"] == ["AAPL"]
    assert (s["n_measured"], s["n_held"]) == (2, 2)


def test_both_kinds_are_kept_apart():
    s = pullback_book.state(held=["AAPL", "MSFT", "NVDA"], unpriced=["NVDA"],
                            saved_copy=["AAPL"], coverage_unverified=False)
    assert s["names"] == ["NVDA"] and s["saved"] == ["AAPL"]
    assert (s["n_measured"], s["n_held"]) == (2, 3)


def test_saved_copy_default_is_none_reads_as_empty():
    s = pullback_book.state(held=["A"], unpriced=[], coverage_unverified=False)
    assert s["saved"] == [] and s["caveat"] is False


def test_unpriced_name_not_in_held_is_unverified():
    s = pullback_book.state(held=["AAPL"], unpriced=["ZZZ"], coverage_unverified=False)
    assert s["caveat"] is True and s["unverified"] is True
    assert s["n_measured"] == 1 and s["n_held"] == 1


@pytest.mark.parametrize("held,unpriced,cov", [
    ("AAPL", "MSFT", False),
    (5, 7, True),
    ({"AAPL": 1}, {"MSFT": 1}, False),
    (None, None, None),
])
def test_bad_inputs_never_raise(held, unpriced, cov):
    s = pullback_book.state(held=held, unpriced=unpriced, coverage_unverified=cov)
    assert set(s) == {"caveat", "names", "saved", "n_measured", "n_held", "unverified"}
    assert s["caveat"] is True and s["unverified"] is True


# ── render_pullback_email ────────────────────────────────────────────────────

def _caveat(names, n_held=5, n_measured=None, unverified=False, saved=()):
    names = list(names)
    return {"caveat": True, "names": names, "saved": list(saved), "n_held": n_held,
            "n_measured": (n_held - len(names)) if n_measured is None else n_measured,
            "unverified": unverified}


def test_no_book_state_and_no_caveat_are_byte_identical():
    base = notify.render_pullback_email(PB, BUILT)
    assert notify.render_pullback_email(PB, BUILT, None) == base
    assert notify.render_pullback_email(PB, BUILT, book_state=None) == base
    clean = pullback_book.state(held=["A", "B"], unpriced=[], coverage_unverified=False)
    assert notify.render_pullback_email(PB, BUILT, book_state=clean) == base
    assert notify.render_pullback_email(PB, BUILT, book_state={"caveat": False}) == base


def test_caveat_keeps_the_figure_and_adds_the_measured_line():
    subject, body = notify.render_pullback_email(PB, BUILT, _caveat(["MSFT", "NVDA"]))
    base_subject, base = notify.render_pullback_email(PB, BUILT)
    assert subject == base_subject
    assert "roughly" in body and "-3.0%" in body and "1.2× market" in body
    line = MEASURED.format(m=3, n=5, names="MSFT, NVDA")
    assert line in body
    # directly under the figure line
    assert body.index("-3.0%") < body.index(line) < body.index("Most exposed")


def test_single_name_wording():
    _, body = notify.render_pullback_email(PB, BUILT, _caveat(["MSFT"], n_held=4))
    assert MEASURED.format(m=3, n=4, names="MSFT") in body


def test_unverified_wording_even_when_names_are_present():
    st = _caveat(["MSFT"], unverified=True)
    _, body = notify.render_pullback_email(PB, BUILT, st)
    assert APPROX in body and "Measured on" not in body
    assert "roughly" in body


def test_saved_copy_only_shows_only_the_approximate_line():
    _, body = notify.render_pullback_email(PB, BUILT, _caveat([], saved=["AAPL"]))
    assert body.count(APPROX) == 1 and "Measured on" not in body
    assert "roughly" in body and "-3.0%" in body


def test_both_kinds_show_measured_then_approximate_each_once():
    st = _caveat(["NVDA"], n_held=4, saved=["AAPL"])
    _, body = notify.render_pullback_email(PB, BUILT, st)
    line = MEASURED.format(m=3, n=4, names="NVDA")
    assert body.count(line) == 1 and body.count(APPROX) == 1
    assert body.index("-3.0%") < body.index(line) < body.index(APPROX) < body.index("Most exposed")


def test_unverified_with_saved_shows_the_approximate_line_once():
    st = _caveat(["NVDA"], unverified=True, saved=["AAPL"])
    _, body = notify.render_pullback_email(PB, BUILT, st)
    assert body.count(APPROX) == 1 and "Measured on" not in body


def test_unknown_counts_fall_back_to_the_approximate_wording():
    st = {"caveat": True, "names": ["MSFT"], "n_held": None, "n_measured": None,
          "unverified": False}
    _, body = notify.render_pullback_email(PB, BUILT, st)
    assert APPROX in body and "Measured on" not in body


def test_most_exposed_and_sp_line_unchanged_in_every_case():
    _, base = notify.render_pullback_email(PB, BUILT)
    for st in (None, {"caveat": False}, _caveat(["MSFT"]), _caveat([], unverified=True)):
        _, body = notify.render_pullback_email(PB, BUILT, st)
        assert "Most exposed: AAPL, NVDA" in body
        assert "S&amp;P 500 closed <b>-2.5%</b> today." in body
        assert "S&amp;P 500 closed <b>-2.5%</b> today." in base


def test_a_name_with_markup_is_escaped():
    _, body = notify.render_pullback_email(PB, BUILT, _caveat(["A<B>", "X&Y"]))
    assert "A&lt;B&gt;, X&amp;Y" in body
    assert "A<B>" not in body


def test_no_figure_means_no_caveat():
    pb = {"index_pct": -1.5}
    base = notify.render_pullback_email(pb, BUILT)
    assert notify.render_pullback_email(pb, BUILT, _caveat(["MSFT"])) == base
    assert notify.render_pullback_email(pb, BUILT, _caveat([], unverified=True)) == base


# ── cron_runner wiring ───────────────────────────────────────────────────────

def test_cron_runner_passes_book_state_to_render_pullback_email():
    src = pathlib.Path(cr.__file__).read_text(encoding="utf-8")
    calls = [n for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "render_pullback_email"]
    assert len(calls) == 1
    kws = {k.arg: k.value for k in calls[0].keywords}
    assert "book_state" in kws
    # ...and it is built by pullback_book.state from the EOD's own facts
    assert "pullback_book.state(" in src
    assert "unpriced=_unpriced_no_px" in src and "saved_copy=_withheld" in src
    assert "coverage_unverified=_held_coverage_unverified" in src


def _run_capturing(monkeypatch, payload):
    seen = {}

    def fake_render(pb, built_at, book_state=None):
        seen["book_state"] = book_state
        return "subj", "<html></html>"

    _patch_defaults(monkeypatch, compute_eod=lambda **_k: payload)
    monkeypatch.setattr(cr, "render_pullback_email", fake_render)
    monkeypatch.setattr(cr, "_send_email", lambda *_a, **_k: True)
    monkeypatch.setattr(cr, "_dedup_state_or_log", lambda *_a, **_k: {})
    monkeypatch.setattr(cr.db, "save_alert_state", lambda *_a, **_k: True)
    cr._run_eod(NOW, force=True)
    return seen["book_state"]


_ROWS = [{"ticker": "AAPL", "shares": 10, "close_price": 200.0}]


def test_eod_clean_night_passes_no_caveat(monkeypatch):
    st = _run_capturing(monkeypatch, _payload(snapshot_rows=_ROWS, pullback=dict(PB)))
    assert st["caveat"] is False and st["n_held"] == 1 and st["n_measured"] == 1


def test_eod_partial_night_names_the_unpriced_holding(monkeypatch):
    st = _run_capturing(monkeypatch, _payload(
        snapshot_rows=_ROWS, held_tickers=["AAPL", "MSFT"], pullback=dict(PB)))
    assert st["caveat"] is True and st["unverified"] is False
    assert st["names"] == ["MSFT"] and (st["n_measured"], st["n_held"]) == (1, 2)


def test_eod_saved_copy_name_is_saved_not_unpriced(monkeypatch):
    st = _run_capturing(monkeypatch, _payload(
        snapshot_rows=_ROWS, held_tickers=["AAPL"], eod_withheld=["AAPL"],
        pullback=dict(PB)))
    assert st["caveat"] is True and st["unverified"] is False
    assert st["names"] == [] and st["saved"] == ["AAPL"]
    assert (st["n_measured"], st["n_held"]) == (1, 1)


def test_eod_no_price_and_saved_copy_names_both_pass_through(monkeypatch):
    st = _run_capturing(monkeypatch, _payload(
        snapshot_rows=_ROWS, held_tickers=["AAPL", "MSFT", "NVDA"],
        eod_withheld=["AAPL"], pullback=dict(PB)))
    assert st["names"] == ["MSFT", "NVDA"] and st["saved"] == ["AAPL"]
    assert (st["n_measured"], st["n_held"]) == (1, 3)


def test_eod_unverified_held_list_is_unverified(monkeypatch):
    p = _payload(snapshot_rows=_ROWS, pullback=dict(PB))
    p.pop("held_tickers")
    st = _run_capturing(monkeypatch, p)
    assert st["caveat"] is True and st["unverified"] is True


def test_eod_coverage_none_with_a_real_held_list_is_unverified(monkeypatch):
    st = _run_capturing(monkeypatch, _payload(
        snapshot_rows=_ROWS, coverage=None, pullback=dict(PB)))
    assert st["caveat"] is True and st["unverified"] is True
    assert st["names"] == [] and st["n_held"] == 1


def test_list_with_odd_members_never_raises():
    s = pullback_book.state(held=[object(), None, ""], unpriced=[None, ""],
                            coverage_unverified=False)
    assert s["caveat"] is False and s["n_held"] == 1

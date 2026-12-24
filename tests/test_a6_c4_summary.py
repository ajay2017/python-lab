"""A6 C4 (lead, failing first; spec c:/tmp/a6_handoff/a6_c4_spec.md): 🧾 Summary's Act Today
strip, its reduce/exit vetoes and badges, and 🧑‍⚖️ The Judge's coherence audit state the
calls that still stand after a trade and "No decision" on the rest, never the pre-trade items
under a caveat and never a green all-clear (owner OQ1-OQ4 as recommended, 2026-12-23).

Two pure decisions in `stale_withhold` (Part 4): `summary_act(read)` for the strip and
`reduce_view(reduce_calls, book)` for the vetoes / badges / audit. app.py is wiring only."""
import pytest

from stock_analyzer import stale_withhold as sw

_SUM_N = ("No decision on {n} {calls} from 🏠 Home's last check or on anything else: your "
          "holdings or sectors changed after it. 🔄 Refresh from Home.")
_SUM_ELSE = ("No decision on anything else: your holdings or sectors changed after 🏠 Home's "
             "last check. 🔄 Refresh from Home.")
_RED_ELSE = ("No reduce/exit decision on any other name: your holdings or sectors changed "
             "after 🏠 Home's last check. 🔄 Refresh from Home.")


def _book(state=sw.CHANGED, touched=frozenset({"BBB"}), sold=frozenset()):
    return {"state": state, "touched": touched, "sold": sold, "built_at": "10:05"}


def _view(active):
    return {"state": "ok", "active": list(active), "n_active": len(active)}


def _partial(kept_active=(), n_withheld=0, book=None):
    v = _view(kept_active)
    return sw.PartialRead(kept=v, withheld=tuple({"t": i} for i in range(n_withheld)),
                          n_kept=len(kept_active), n_withheld=n_withheld,
                          book=book or _book())


def _read(state, *, view=None, partial=None):
    b = _book(state, frozenset(), frozenset()) if state == sw.CURRENT else _book(state)
    return {"view": view, "brief": None, "why": None, "book": b, "partial": partial}


# ── summary_act ──────────────────────────────────────────────────────────────

def test_current_book_with_a_view_renders_todays_strip():
    v = _view([{"kind": "stop_breach", "ticker": "AAA"}])
    out = sw.summary_act(_read(sw.CURRENT, view=v))
    assert out["mode"] == "normal" and out["view"] is v and out["line"] is None


@pytest.mark.parametrize("view", [None, {"state": "offline"}, "x"])
def test_current_book_without_an_online_view_is_offline(view):
    out = sw.summary_act(_read(sw.CURRENT, view=view))
    assert out["mode"] == "offline" and out["view"] is None
    assert out["line"] == sw.text("offline")


@pytest.mark.parametrize("nw, calls", [(1, "call"), (3, "calls")])
def test_changed_with_withheld_calls_names_the_count(nw, calls):
    p = _partial([{"kind": "deterioration_exit", "ticker": "AAA"}], n_withheld=nw)
    out = sw.summary_act(_read(sw.CHANGED, partial=p))
    assert out["mode"] == "changed"
    assert out["view"] is p.kept          # the kept calls render, from the filtered Brief
    assert out["line"] == _SUM_N.format(n=nw, calls=calls)
    assert (out["n_kept"], out["n_withheld"]) == (1, nw)


def test_changed_with_kept_calls_and_nothing_withheld_still_withholds_the_rest():
    p = _partial([{"kind": "deterioration_exit", "ticker": "AAA"}], n_withheld=0)
    out = sw.summary_act(_read(sw.CHANGED, partial=p))
    assert out["mode"] == "changed" and out["line"] == _SUM_ELSE


def test_changed_with_nothing_kept_or_withheld_is_no_decision():
    out = sw.summary_act(_read(sw.CHANGED, partial=_partial((), 0)))
    assert out["mode"] == "changed" and out["line"] == sw.text("changed")


@pytest.mark.parametrize("partial", [None, {"kept": {}}, "x", object()])
def test_changed_without_a_partial_read_is_no_decision_and_renders_nothing(partial):
    out = sw.summary_act(_read(sw.CHANGED, partial=partial))
    assert out["mode"] == "changed" and out["view"] is None
    assert out["line"] == sw.text("changed")
    assert (out["n_kept"], out["n_withheld"]) == (0, 0)


def test_unread_book_says_home_hasnt_checked():
    out = sw.summary_act(_read(sw.UNREAD))
    assert out["mode"] == "unread" and out["view"] is None
    assert out["line"] == sw.text("unread")


@pytest.mark.parametrize("read", [None, "x", {}, {"book": None}, {"book": {"state": "weird"}},
                                  _read(sw.OFFLINE)])
def test_offline_or_unreadable_read_is_offline(read):
    out = sw.summary_act(read)
    assert out["mode"] == "offline" and out["view"] is None
    assert out["line"] == sw.text("offline")


def test_summary_act_never_raises_and_never_says_out_of_date():
    class Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("x")
    assert sw.summary_act(Boom())["mode"] == "offline"
    for st_ in (sw.CURRENT, sw.CHANGED, sw.UNREAD, sw.OFFLINE):
        line = sw.summary_act(_read(st_, partial=_partial((), 2))).get("line") or ""
        assert "out of date" not in line and "Checked before" not in line


# ── reduce_view ──────────────────────────────────────────────────────────────

_RC = {"AAA": {"kind": "deterioration_exit", "ticker": "AAA"},           # name-level
       "CCC": {"ticker": "CCC", "action": {"type": "TRIM_TO_TARGET"}},   # book-level
       "DDD": {"kind": "fixed_trim_done", "ticker": "DDD"},              # name-level hold
       "EEE": {"kind": "risk_off_done", "ticker": "EEE"},                # book-level hold
       "BBB": {"kind": "deterioration_exit", "ticker": "BBB"}}           # touched


def test_reduce_view_current_is_the_cache_as_given():
    out = sw.reduce_view(_RC, _book(sw.CURRENT, frozenset(), frozenset()))
    assert out == {"state": sw.CURRENT, "calls": _RC, "n_withheld": 0, "text": None}
    assert out["calls"] is not _RC          # a copy: the cache is never mutated through it


def test_reduce_view_current_and_empty_is_checked_and_clean():
    out = sw.reduce_view({}, _book(sw.CURRENT, frozenset(), frozenset()))
    assert out["calls"] == {} and out["text"] is None


def test_reduce_view_changed_keeps_only_untouched_name_level_calls():
    out = sw.reduce_view(_RC, _book())
    assert out["state"] == sw.CHANGED
    assert out["calls"] == {"AAA": _RC["AAA"], "DDD": _RC["DDD"]}
    assert out["n_withheld"] == 3
    assert out["text"] == _RED_ELSE


def test_reduce_view_changed_with_nothing_kept_is_no_decision():
    rc = {"CCC": _RC["CCC"]}
    out = sw.reduce_view(rc, _book())
    assert out["calls"] == {} and out["n_withheld"] == 1
    assert out["text"] == sw.text("changed", noun="reduce/exit")
    empty = sw.reduce_view({}, _book())     # an empty cache after a trade is NOT "none"
    assert empty["calls"] == {} and empty["text"] == sw.text("changed", noun="reduce/exit")


def test_reduce_view_changed_with_every_name_touched_withholds_all():
    out = sw.reduce_view(_RC, _book(touched=None, sold=None))
    assert out["calls"] == {} and out["n_withheld"] == len(_RC)


def test_reduce_view_unread_and_offline_have_no_calls():
    u = sw.reduce_view(_RC, _book(sw.UNREAD))
    assert u["calls"] is None and u["text"] == sw.text("unread", noun="reduce/exit")
    for book in (_book(sw.OFFLINE), None, "x", {"state": "weird"}):
        o = sw.reduce_view(_RC, book)
        assert o["state"] == sw.OFFLINE and o["calls"] is None
        assert o["text"] == sw.text("offline", noun="reduce/exit")
    o = sw.reduce_view(None, _book(sw.CURRENT, frozenset(), frozenset()))
    assert o["state"] == sw.OFFLINE and o["calls"] is None


def test_reduce_view_never_raises():
    out = sw.reduce_view({"AAA": object(), 5: None}, _book())
    assert out["state"] == sw.CHANGED and out["calls"] == {}


# ── review r1: the Judge's uncovered row and the kept partial sale's floor ───

def test_judge_row_text_is_never_none_for_a_kept_hold_entry():
    # A name-level hold stands in reduce_view but is no ACTIVE call, so the Judge's veto on it
    # is uncovered; reduce_read answers "hold" with no text. The row must still state itself.
    rc = {"BBB": {"kind": "fixed_trim_done", "ticker": "BBB"}}
    book = _book(touched=frozenset({"ZZZ"}))
    assert sw.reduce_read(rc, book, "BBB")["text"] is None          # the r1 cause
    assert sw.judge_row_text(rc, book, "BBB") == sw.text("changed", ticker="BBB")


def test_judge_row_text_withheld_and_portfolio_wide_and_bad_inputs():
    book = _book()
    assert sw.judge_row_text(_RC, book, "CCC") == sw.text("changed", ticker="CCC")
    assert sw.judge_row_text(_RC, _book(sold=frozenset({"BBB"})), "BBB") == \
        sw.text("changed", ticker="BBB", sold=True)
    assert sw.judge_row_text(_RC, book, "_PORTFOLIO_WIDE") == sw.text("changed", noun="portfolio-wide")
    for bad in (None, "", 5):
        out = sw.judge_row_text(_RC, book, bad)
        assert isinstance(out, str) and out.startswith("No ")
    assert sw.judge_row_text(object(), object(), "AAA").startswith("No ")


def test_summary_row_rider_marks_a_kept_partial_sale_as_a_floor(monkeypatch):
    monkeypatch.setattr(sw, "name_sell", lambda read, t: {
        "state": "sells", "entry": {"exit": False, "shares": 10, "floor": True},
        "text": "x", "refresh": True})
    rider = sw.summary_row_rider({"book": _book()}, "aaa")
    assert rider == "At least this sale; the rest of today's call on AAA: No decision."
    assert "10" not in rider                       # no share count (Hide values)


@pytest.mark.parametrize("ans", [
    {"state": "sells", "entry": {"exit": True}},                   # a full exit stands as is
    {"state": "sells", "entry": {"exit": False, "shares": 3}},     # no floor flag: CURRENT shape
    {"state": "withheld", "entry": None}, {"state": "none"}, None, "x"])
def test_summary_row_rider_is_none_unless_a_floor(monkeypatch, ans):
    monkeypatch.setattr(sw, "name_sell", lambda read, t: ans)
    assert sw.summary_row_rider({"book": _book()}, "AAA") is None


def test_summary_row_rider_never_raises(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(sw, "name_sell", boom)
    assert sw.summary_row_rider({"book": _book()}, "AAA") is None
    assert sw.summary_row_rider(None, None) is None


# ── app.py wiring ────────────────────────────────────────────────────────────

def _app():
    import ast, pathlib
    from tests._ast_cache import shared_tree
    app = pathlib.Path(__file__).resolve().parents[1] / "app.py"
    return app.read_text(encoding="utf-8"), shared_tree(app), ast


def test_app_wiring_pins():
    src, tree, ast = _app()
    assert src.count("stale_withhold.summary_act(") == 1
    assert src.count("stale_withhold.reduce_view(") >= 2           # Summary + The Judge
    assert '_render_stale_refresh("summary_act")' in src
    assert '_render_stale_refresh("judge")' in src
    # The pre-trade caveat line and mode are gone from Summary.
    assert "home_currency.pre_trade_line(" not in src
    assert "home_currency.summary_act_mode(" not in src
    assert "Checked before your holdings last changed" not in src
    # Summary's memo_state reads (the green reads and the thesis write) pass the live holdings
    # signature. (📡 Signals' reads are C5's.)
    seen = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in ("_sm_memo_state", "_pth_memo_state")
                and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func) == "home_currency.memo_state"):
            seen.add(node.targets[0].id)
            assert any(k.arg == "live_sig" for k in node.value.keywords), ast.unparse(node)
    assert seen == {"_sm_memo_state", "_pth_memo_state"}
    # The Judge audit reads the per-name withholding, never the raw cache behind a two-leg gate.
    assert "_jr_reduce_verified" not in src and "_sm_reduce_verified" not in src
    assert "stale_withhold.judge_row_text(" in src
    assert "stale_withhold.summary_row_rider(" in src
    # The weekly thesis row is saved only from a CURRENT book (review r1 NB).
    i = src.index("home_currency.thesis_write_allowed(_pth_memo_state")
    assert "stale_withhold.CURRENT" in src[i - 600:i + 300]

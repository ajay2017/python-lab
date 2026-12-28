"""Batch 1b C3b (docs/plans/batch-1b-golden-rule-legs.md, C3 design item 1): the one assembly of
the per-ticker buy / add call (`stock_analyzer.buy_call_relay`), shared by 🏠 Research and later
the Scanner and Catalyst Watch.

* `bundle_for`: held data wins over Grow's composites; a bundle with no `rec` / `etf_rec` is
  skipped; never raises.
* `compose`: refuses a book without `group_read` (the fail-open pin: a surface's own book dict
  would drop the group cap); every argument reaches `decide` / `research_view` as mapped; size is
  asked for only on a not-held decision that offers one; an exception is not swallowed; the view
  equals the by-hand composition on the REAL `buy_decision` for a not-held and a held name.
* `row_call`: badge / title / tone, else the not-analysed row.
* The module imports no streamlit.

* app.py (AST pins): `_relay_buy_view` reads `_buy_book_inputs()` when no book is passed and calls
  `buy_call_relay.compose`; 🏠 Research (`if _qr_t:`) calls `_relay_buy_view` and no longer calls
  `buy_decision.decide` / `research_view` itself; 📈 Analysis holds app.py's only direct `decide`.
"""
import ast
import pathlib

import pytest

from stock_analyzer import act_sell_mention as asm
from stock_analyzer import buy_call_relay as bcr
from stock_analyzer import buy_decision as bd
from stock_analyzer import group_cap_surfaces
from tests._ast_cache import shared_tree
from tests.test_buy_decision import (
    EPOCH, NOW, ROOM, SIZE_OK, TICKER, TODAY, _book, _bundle, _decide, _etf_bundle, _held_book,
    _run,
)

pytestmark = pytest.mark.fast

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_MOD = _ROOT / "stock_analyzer" / "buy_call_relay.py"


# ───────────────────────────── bundle_for ─────────────────────────────────────────────
def test_bundle_for_held_data_wins_over_grow_composites():
    held, grow = _bundle(), _bundle()
    assert bcr.bundle_for("AAA", {"AAA": held}, {"AAA": grow}) is held


def test_bundle_for_falls_back_to_grow_composites():
    grow = _bundle()
    assert bcr.bundle_for("AAA", {"BBB": _bundle()}, {"AAA": grow}) is grow
    assert bcr.bundle_for("AAA", None, {"AAA": grow}) is grow


def test_bundle_for_reads_a_lower_case_or_padded_ticker():
    b = _bundle()
    assert bcr.bundle_for("  aaa ", {"AAA": b}, None) is b


@pytest.mark.parametrize("bad", [{}, {"rec": None}, {"rec": "Buy"}, {"sector": "Tech"},
                                 {"etf_rec": []}, "bundle", 7, None])
def test_bundle_for_skips_a_bundle_that_is_not_decide_grade(bad):
    good = _bundle()
    # falls through to the other source, then None
    assert bcr.bundle_for("AAA", {"AAA": bad}, {"AAA": good}) is good
    assert bcr.bundle_for("AAA", {"AAA": bad}, {"AAA": bad}) is None
    assert bcr.bundle_for("AAA", {"AAA": bad}, None) is None


def test_bundle_for_returns_an_etf_bundle_that_has_only_etf_rec():
    etf = {"etf_rec": {"label": "Buy"}, "asset_type": "ETF"}
    assert bcr.bundle_for("SPY", {"SPY": etf}, None) is etf


@pytest.mark.parametrize("held,grow", [(None, None), ("x", 3), ([], [1]), ({}, {})])
def test_bundle_for_non_dict_or_empty_sources_are_none(held, grow):
    assert bcr.bundle_for("AAA", held, grow) is None


@pytest.mark.parametrize("t", ["", "   ", None])
def test_bundle_for_empty_ticker_is_none(t):
    assert bcr.bundle_for(t, {"": _bundle(), "AAA": _bundle()}, None) is None


# ───────────────────────────── compose: wiring with recorders ─────────────────────────────
VI = {"act_note": {"note": 1}, "sells_checked": True, "reduce_call": False,
      "stop_breached": False, "withheld_line": "WL", "withheld_caption": "WC", "sells": set()}
RUN = {"run_ctx": {"x": 1}, "tone_state": "T", "home_state": "H", "trend_state": "S",
       "sold": set()}
PC = {"price_check": 1}
BUDGET = {"state": "ok"}
VIEW = {"badge": "B", "tone": "green", "title": "TT", "body": "", "source": None,
        "caption": None}


class _Rec:
    """Recorders for ticker_inputs / decide / research_view, plus size_for / view_inputs_for."""
    def __init__(self, monkeypatch, dec):
        self.dec = dec
        self.calls = {"ti": [], "decide": [], "view": [], "size": [], "vi": []}
        self.ti = {"sctx": {"sector": "S"}, "news_items": [{"t": 1}]}

        def ti(*a, **k):
            self.calls["ti"].append((a, k))
            return self.ti

        def decide(**k):
            self.calls["decide"].append(k)
            return self.dec

        def view(*a, **k):
            self.calls["view"].append((a, k))
            return VIEW
        monkeypatch.setattr(bd, "ticker_inputs", ti)
        monkeypatch.setattr(bd, "decide", decide)
        monkeypatch.setattr(bd, "research_view", view)

    def size_for(self, d):
        self.calls["size"].append(d)
        return {"sized": True}

    def vi_for(self, d):
        self.calls["vi"].append(d)
        return VI

    def run(self, book=None, **over):
        book = {"pdf": "PDF", "built_at": "10:00", "group_read": {"g": 1}} \
            if book is None else book
        kw = dict(book=book, run=RUN, price_check=PC, size_for=self.size_for,
                  view_inputs_for=self.vi_for, budget=BUDGET, today=TODAY, now_et=NOW,
                  epoch=EPOCH)
        kw.update(over)
        return bcr.compose("NEWT", {"rec": {}}, **kw), kw


@pytest.mark.parametrize("book", [
    {"pdf": None, "built_at": "x"}, {}, None, "book", [],
    # C3c-2 (carry-in 1): a None / non-dict group read is refused too (`apply_group` treats None
    # as "not wired", which would fail open)
    {"pdf": None, "built_at": "x", "group_read": None},
    {"pdf": None, "built_at": "x", "group_read": "x"},
])
def test_compose_fails_closed_on_a_book_without_group_read_never_open(monkeypatch, book):
    # THE fail-open pin: a surface that builds its own book dict drops the group cap, so
    # compose refuses it rather than state a call the cap never saw.
    rec = _Rec(monkeypatch, {"held": False, "offer_size": False})
    with pytest.raises(ValueError):
        bcr.compose("NEWT", {"rec": {}}, book=book, run=RUN, price_check=PC,
                    size_for=rec.size_for, view_inputs_for=rec.vi_for, budget=BUDGET,
                    today=TODAY, now_et=NOW, epoch=EPOCH)
    assert rec.calls["decide"] == [] and rec.calls["view"] == []


def test_compose_refuses_a_book_whose_group_read_is_none(monkeypatch):
    rec = _Rec(monkeypatch, {"held": False, "offer_size": False})
    with pytest.raises(ValueError):
        rec.run(book={"pdf": None, "built_at": "x", "group_read": None})
    assert rec.calls["decide"] == [] and rec.calls["view"] == []


def test_compose_passes_decide_exactly_its_inputs(monkeypatch):
    rec = _Rec(monkeypatch, {"held": False, "offer_size": False})
    bundle = {"rec": {}}
    book = {"pdf": "PDF", "built_at": "10:00", "group_read": {"g": 1}}
    bcr.compose("NEWT", bundle, book=book, run=RUN, price_check=PC, size_for=rec.size_for,
                view_inputs_for=rec.vi_for, budget=BUDGET, today=TODAY, now_et=NOW,
                epoch=EPOCH)
    assert rec.calls["ti"] == [(("NEWT", bundle, "PDF"), {})]
    assert rec.calls["decide"] == [dict(
        ticker="NEWT", bundle=bundle, sctx=rec.ti["sctx"], news_items=rec.ti["news_items"],
        book=book, run=RUN, today=TODAY, now_et=NOW, epoch=EPOCH, price_check=PC,
        group_behind_hold=False)]


def test_compose_maps_every_research_view_argument(monkeypatch):
    dec = {"held": False, "offer_size": True}
    rec = _Rec(monkeypatch, dec)
    out, _ = rec.run()
    (args, kw), = rec.calls["view"]
    assert args == (dec,)
    assert kw == dict(
        ticker="NEWT", act_note=VI["act_note"], sells_checked=True, reduce_call=False,
        tone_state="T", home_state="H", trend_state="S", built_at="10:00", budget=BUDGET,
        stop_breached=False, size={"sized": True}, withheld_line="WL",
        withheld_caption="WC", today=TODAY, now_et=NOW)
    assert out["view"] is VIEW


def test_compose_returns_exactly_the_five_keys(monkeypatch):
    dec = {"held": False, "offer_size": True}
    rec = _Rec(monkeypatch, dec)
    out, _ = rec.run()
    assert set(out) == {"decision", "inputs", "size", "vi", "view"}
    assert out["decision"] is dec and out["inputs"] is rec.ti and out["vi"] is VI
    assert out["size"] == {"sized": True}


def test_compose_sizes_once_a_not_held_decision_that_offers_a_size(monkeypatch):
    dec = {"held": False, "offer_size": True}
    rec = _Rec(monkeypatch, dec)
    rec.run()
    assert rec.calls["size"] == [dec]


@pytest.mark.parametrize("dec", [
    {"held": True, "offer_size": True},
    {"held": False, "offer_size": False},
    {"held": False},
    {"offer_size": True, "held": None},      # held unknown is not "not held": still asks
])
def test_compose_size_gate(monkeypatch, dec):
    rec = _Rec(monkeypatch, dec)
    rec.run()
    asks = dec.get("held") is not True and dec.get("offer_size") is True
    assert len(rec.calls["size"]) == (1 if asks else 0)
    (_, kw), = rec.calls["view"]
    assert kw["size"] == ({"sized": True} if asks else None)


def test_compose_view_inputs_called_once_with_the_decision(monkeypatch):
    dec = {"held": True}
    rec = _Rec(monkeypatch, dec)
    rec.run()
    assert rec.calls["vi"] == [dec]


def test_compose_does_not_swallow_a_decide_exception(monkeypatch):
    rec = _Rec(monkeypatch, {})

    def boom(**k):
        raise RuntimeError("decide blew up")
    monkeypatch.setattr(bd, "decide", boom)
    with pytest.raises(RuntimeError):
        rec.run()


# ───────────────────── compose on the REAL buy_decision (equivalence) ─────────────────────
# C3c-2 (carry-in 1): the real book always carries a dict group read (`read_from_cache` never
# returns None); the clear read is what a book with no correlated group reads.
CLEAR_READ = {"state": "not_applicable"}
UNREAD_READ = group_cap_surfaces.read_from_cache(None, TODAY, EPOCH)


def _vi_for(d):
    held = isinstance(d, dict) and d.get("held") is True
    return {"act_note": asm.analysis_plan_note(TICKER, bd.plan_kind(d), frozenset(), held=held,
                                               reduce_call=False, surface="research"),
            "sells_checked": True, "reduce_call": False, "stop_breached": False,
            "withheld_line": None, "withheld_caption": None, "sells": frozenset()}


@pytest.mark.parametrize("name,book,bundle", [
    ("not_held", _book(group_read=CLEAR_READ), _bundle()),
    ("held", _held_book(group_read=CLEAR_READ), _bundle()),
    ("etf_not_held", _book(group_read=CLEAR_READ), _etf_bundle()),
    ("not_held_group_unread", _book(group_read=UNREAD_READ), _bundle()),
])
def test_compose_equals_the_by_hand_composition_on_the_real_buy_decision(name, book, bundle):
    run = _run()
    asked = []

    def size_for(d):
        asked.append(d)
        return SIZE_OK
    out = bcr.compose(TICKER, bundle, book=book, run=run, price_check=None, size_for=size_for,
                      view_inputs_for=_vi_for, budget=ROOM, today=TODAY, now_et=NOW,
                      epoch=EPOCH)
    # by hand
    ti = bd.ticker_inputs(TICKER, bundle, book["pdf"])
    dec = bd.decide(ticker=TICKER, bundle=bundle, sctx=ti["sctx"], news_items=ti["news_items"],
                    book=book, run=run, today=TODAY, now_et=NOW, epoch=EPOCH, price_check=None)
    size = SIZE_OK if (dec.get("held") is not True and dec.get("offer_size") is True) else None
    vi = _vi_for(dec)
    view = bd.research_view(
        dec, ticker=TICKER, act_note=vi["act_note"], sells_checked=True, reduce_call=False,
        tone_state=run["tone_state"], home_state=run["home_state"],
        trend_state=run["trend_state"], built_at=book["built_at"], budget=ROOM,
        stop_breached=False, size=size, withheld_line=None, withheld_caption=None,
        today=TODAY)
    assert out["decision"] == dec
    assert out["view"] == view
    assert out["size"] == size
    assert bool(asked) == (size is not None)
    # control: the call is a real one, not an empty-dict tautology
    assert out["view"]["badge"]
    if name == "not_held_group_unread":
        # the unread group read HOLDS a not-held Buy (never a size): `group_unread`
        assert out["decision"]["offer_size"] is False
        assert out["decision"]["hold"]["check"] == "group_unread"
        assert not asked


def test_the_equivalence_fixtures_cover_a_sized_buy_and_a_held_add():
    book = _book(group_read=CLEAR_READ)
    d = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=bd.ticker_inputs(
        TICKER, _bundle(), book["pdf"])["sctx"], news_items=None, book=book, run=_run(),
        today=TODAY, now_et=NOW, epoch=EPOCH)
    assert d["held"] is False and d["offer_size"] is True
    h = bd.decide(ticker=TICKER, bundle=_bundle(), sctx={"sector": "Technology",
                                                         "classified": True},
                  news_items=None, book=_held_book(group_read=CLEAR_READ), run=_run(),
                  today=TODAY, now_et=NOW, epoch=EPOCH)
    assert h["held"] is True


# ───────────────────────────── row_call ─────────────────────────────────────────────────
def test_row_call_reads_badge_title_and_tone():
    v = {"badge": "Buy today", "tone": "green", "title": "Buy today — 5 shares", "body": "b"}
    assert bcr.row_call(v) == {"call": "Buy today", "why": "Buy today — 5 shares. B",
                               "tone": "green", "cell": "🟢 Buy today"}


@pytest.mark.parametrize("v", [None, "a string", 5, [], {}, {"title": "t", "tone": "green"},
                               {"badge": "b", "tone": "green"}, {"badge": "b", "title": "t"}])
def test_row_call_not_analysed_for_anything_unusable(v):
    assert bcr.row_call(v) == {"call": bcr.NOT_ANALYSED_CALL, "why": bcr.NOT_ANALYSED_WHY,
                               "tone": "grey", "cell": "⚪ No decision"}


def test_not_analysed_wording_is_a_no_decision_line():
    assert bcr.NOT_ANALYSED_CALL == "No decision"
    assert bcr.NOT_ANALYSED_WHY.startswith("No decision")


# ───────────────────────────── purity ─────────────────────────────────────────────────
def test_module_imports_no_streamlit():
    tree = ast.parse(_MOD.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            assert not any(a.name.split(".")[0] == "streamlit" for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            assert (n.module or "").split(".")[0] != "streamlit"


# ───────────────────── app.py wiring (AST; phase 2) ───────────────────────────────────
_APP = _ROOT / "app.py"


def _calls_in(root, name, base=None):
    out = []
    for n in ast.walk(root):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if base is None and isinstance(f, ast.Name) and f.id == name:
            out.append(n)
        elif (base is not None and isinstance(f, ast.Attribute) and f.attr == name
              and isinstance(f.value, ast.Name) and f.value.id == base):
            out.append(n)
    return out


def _relay_fn():
    fns = [n for n in ast.walk(shared_tree(_APP))
           if isinstance(n, ast.FunctionDef) and n.name == "_relay_buy_view"]
    assert len(fns) == 1
    return fns[0]


def _research_if():
    hits = [n for n in ast.walk(shared_tree(_APP))
            if isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "_qr_t"]
    assert len(hits) == 1
    return hits[0]


def test_relay_buy_view_reads_the_book_when_none_is_passed_and_calls_compose():
    fn = _relay_fn()
    books = _calls_in(fn, "_buy_book_inputs")
    assert len(books) == 1
    assert any(isinstance(n, ast.IfExp) and isinstance(n.test, ast.Compare)
               and ast.unparse(n.test) == "book is None"
               and n.body is books[0] or False for n in ast.walk(fn))
    composes = _calls_in(fn, "compose", "buy_call_relay")
    assert len(composes) == 1
    kws = {k.arg: ast.unparse(k.value) for k in composes[0].keywords}
    assert kws["book"] == "_rb_bk" and kws["run"] == "_rb_rcx" and kws["price_check"] == "_rb_pc"
    assert kws["size_for"] == "_rb_size_for"
    assert kws["budget"] == "_get_or_offline(st.session_state, '_new_position_budget_cache')"
    assert kws["view_inputs_for"].startswith("lambda _rb_d: _decision_view_inputs(")
    assert "_rb_d, view_pdf, surface=surface" in kws["view_inputs_for"]


def test_research_calls_the_relay_and_never_decides_or_builds_the_view_itself():
    block = _research_if()
    relays = _calls_in(block, "_relay_buy_view")
    assert len(relays) == 1
    kws = {k.arg: ast.unparse(k.value) for k in relays[0].keywords}
    assert kws == {"view_pdf": "port_df", "portfolio_value": "portfolio_value",
                   "net_capital": "_f255_net_cap", "ncap": "_f255_nc", "surface": "'research'"}
    for name in ("decide", "research_view", "ticker_inputs"):
        assert not _calls_in(block, name, "buy_decision"), name


def test_app_py_keeps_exactly_one_direct_decide_call_the_analysis_loop():
    # Count at HEAD before C3b was 2 (📈 Analysis + 🏠 Research); Research moved into compose.
    assert len(_calls_in(shared_tree(_APP), "decide", "buy_decision")) == 1


# ═══════════════════ batch 1b C3c-2: the relay hardened for many rows ═══════════════════
import datetime as _dt
from zoneinfo import ZoneInfo

from stock_analyzer import entry_eligibility as _ee
from stock_analyzer import price_dispute_hold as _pdh
from stock_analyzer.constants import EARNINGS_IMMINENT_DAYS, RELAY_BUNDLE_MAX_AGE_SEC

_ZET = ZoneInfo("America/New_York")
_BAD_TEXT = ("$", "**")


def _v(badge="Buy today", tone="green", title="T", body="", caption=None):
    return {"badge": badge, "tone": tone, "title": title, "body": body, "source": None,
            "caption": caption}


# ── row_call: cell, body on a Buy today, caption ───────────────────────────────────────────
def test_row_call_buy_today_appends_the_body_and_a_caption():
    out = bcr.row_call(_v(title="✅ Buy today — the entry checks pass",
                          body="  Share count: ▶ Analyze X. Not checked: a.  ",
                          caption=" Cap. "))
    assert out["why"] == ("✅ Buy today — the entry checks pass. Share count: ▶ Analyze X. "
                          "Not checked: a. Cap.")
    assert out["cell"] == "🟢 Buy today" and out["call"] == "Buy today"


def test_row_call_other_calls_keep_the_title_only_but_still_take_a_caption():
    out = bcr.row_call(_v(badge="Not an entry today", tone="amber", title="Not an entry today — x",
                          body="ignored body", caption="⚪ Cap"))
    assert out["why"] == "Not an entry today — x ⚪ Cap"
    assert out["cell"] == "🟠 Not an entry today"
    assert bcr.row_call(_v(badge="Not a buy", tone="grey", title="t", body="b"))["why"] == "t"
    # a held add call appends its body (C3c-4); see tests/test_scanner_relay_c3c.py
    assert bcr.row_call(_v(badge="No add today", tone="amber", title="No add today — x",
                           body="the reason"))["why"] == "No add today — x. The reason"


@pytest.mark.parametrize("body,caption", [("", None), (None, ""), ("   ", "  "), (5, 7)])
def test_row_call_ignores_an_empty_or_non_text_body_and_caption(body, caption):
    assert bcr.row_call(_v(title="t", body=body, caption=caption))["why"] == "t"


def test_row_call_tone_dots_and_an_unknown_tone_reads_grey():
    assert bcr.TONE_DOT == {"green": "🟢", "amber": "🟠", "grey": "⚪", "red": "🔴"}
    for tone, dot in bcr.TONE_DOT.items():
        assert bcr.row_call(_v(badge="B", tone=tone))["cell"] == f"{dot} B"
    assert bcr.row_call(_v(badge="B", tone="purple"))["cell"] == "⚪ B"
    assert bcr.row_call(_v(badge="B", tone=["unhashable"]))["cell"] == "⚪ No decision"


def test_row_call_not_analysed_row_is_grey_with_the_no_decision_cell():
    assert bcr.row_call(None) == {"call": "No decision", "why": bcr.NOT_ANALYSED_WHY,
                                  "tone": "grey", "cell": "⚪ No decision"}


def test_crash_row_is_exactly_the_buy_check_couldnt_run_row():
    assert bcr.crash_row() == {"call": "No decision",
                               "why": "No decision — the buy check couldn't run",
                               "tone": "grey", "cell": "⚪ No decision"}


# ── needs_price_check ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("bundle", [_bundle("Buy"), _bundle("Strong Buy"), _etf_bundle("Buy")])
def test_needs_price_check_true_for_a_not_held_buy(bundle):
    assert bcr.needs_price_check(TICKER, bundle, set()) is True
    assert bcr.needs_price_check(" newt ", bundle, {"OTHER"}) is True


@pytest.mark.parametrize("bundle,held", [
    (_bundle("Buy"), {TICKER}), (_bundle("Hold"), set()), (_bundle("Sell"), set()),
    (_bundle("Strong Sell"), set()), (_etf_bundle("Hold"), set()), ({}, set()),
    # a bundle the verdict basis reads as withheld never reads the cross-check
    (None, set()),
])
def test_needs_price_check_false_when_decide_would_not_read_it(bundle, held):
    assert bcr.needs_price_check(TICKER, bundle, held) is False


def test_needs_price_check_fails_toward_reading_it():
    broken = _bundle()
    del broken["rec"]["label"]               # an "equity" basis whose card has no label: raises
    assert bcr.needs_price_check(TICKER, broken, set()) is True
    assert bcr.needs_price_check(TICKER, _bundle(), None) is True        # no held set


# ── carry-in 4: the cross-check is read only when `decide` reads it ──────────────────────────
def _pc_states():
    meas = lambda ok: {"rows": {TICKER: {"prev_ok": ok, "prev_gap_pct": 1.2, "live_ok": None}},
                       "measured_at": NOW}
    return {"DISPUTED": _pdh.ticker_input(TICKER, meas(False), paused=False),
            "AGREE": _pdh.ticker_input(TICKER, meas(True), paused=False),
            "UNCHECKED": _pdh.ticker_input(TICKER, None, paused=False)}


def _decide_with(bundle, held, pc):
    book = _book(group_read=CLEAR_READ, held_set=({TICKER} if held else set()))
    ti = bd.ticker_inputs(TICKER, bundle, book["pdf"])
    return bd.decide(ticker=TICKER, bundle=bundle, sctx=ti["sctx"], news_items=ti["news_items"],
                     book=book, run=_run(), today=TODAY, now_et=NOW, epoch=EPOCH,
                     price_check=pc)


_INVARIANT_BUNDLES = [
    ("buy", _bundle("Buy")), ("strong_buy", _bundle("Strong Buy")), ("hold", _bundle("Hold")),
    ("sell", _bundle("Sell")), ("strong_sell", _bundle("Strong Sell")),
    ("etf_buy", _etf_bundle("Buy")), ("etf_hold", _etf_bundle("Hold")),
    ("withheld_empty", {}), ("none", None),
]


def test_decide_is_blind_to_the_price_check_wherever_needs_price_check_is_false():
    states = _pc_states()
    assert set(states) == {"DISPUTED", "AGREE", "UNCHECKED"}
    assert states["DISPUTED"]["state"] == _pdh.DISPUTED
    assert states["AGREE"]["state"] == _pdh.AGREE
    assert states["UNCHECKED"]["state"] == _pdh.UNCHECKED
    seen_false = seen_true = 0
    for name, bundle in _INVARIANT_BUNDLES:
        for held in (False, True):
            needs = bcr.needs_price_check(TICKER, bundle, {TICKER} if held else set())
            out = {k: _decide_with(bundle, held, pc) for k, pc in states.items()}
            out["NOT_WIRED"] = _decide_with(bundle, held, None)
            if not needs:
                seen_false += 1
                first = out["UNCHECKED"]
                for k, d in out.items():
                    assert d == first, (name, held, k)
            else:
                seen_true += 1
                # control: where it IS read, the three states differ (a dispute holds, an
                # unchecked price carries a note) so the invariant above can fail
                assert out["DISPUTED"] != out["AGREE"], (name, held)
                assert out["UNCHECKED"] != out["AGREE"], (name, held)
    assert seen_false >= 10 and seen_true == 3      # not-held Buy, Strong Buy, ETF Buy


# ── the real decide: a dispute holds, an unchecked price sizes with a note ───────────────────
def _compose_real(bundle, pc, book=None):
    return bcr.compose(TICKER, bundle, book=book or _book(group_read=CLEAR_READ), run=_run(),
                       price_check=pc, size_for=lambda d: SIZE_OK, view_inputs_for=_vi_for,
                       budget=ROOM, today=TODAY, now_et=NOW, epoch=EPOCH)


def test_a_disputed_price_holds_a_not_held_buy_in_the_row():
    out = _compose_real(_bundle(), _pc_states()["DISPUTED"])
    row = bcr.row_call(out["view"])
    assert row["call"] == "Not an entry today" and row["tone"] == "amber"
    assert "two price sources disagree" in row["why"]
    assert row["cell"] == "🟠 Not an entry today"


def test_an_unchecked_price_still_sizes_with_the_not_checked_note_in_the_row():
    # owner XcheckBuyHold answer 4: unchecked SIZES, with a visible note (parity with Research)
    out = _compose_real(_bundle(), _pc_states()["UNCHECKED"])
    row = bcr.row_call(out["view"])
    assert row["call"] == "Buy today"
    assert "couldn't be checked against a second source" in row["why"]
    assert row["why"].startswith("✅ Buy today — the entry checks pass. Share count: ▶ Analyze")


def test_a_bundle_without_news_raw_reads_news_unchecked_never_clean():
    b = _bundle()
    assert "news_raw" not in b and "news_status" not in b
    out = _compose_real(b, _pc_states()["AGREE"])
    assert [u["check"] for u in out["decision"]["unchecked"]] == ["news"]
    row = bcr.row_call(out["view"])
    assert row["call"] == "Buy today"
    assert "Not checked: " + out["decision"]["unchecked"][0]["why"] in row["why"]


# ── age_row ────────────────────────────────────────────────────────────────────────────────
def _iso_utc(dt):
    return dt.astimezone(_dt.timezone.utc).isoformat()


def _stale_why(t, when):
    return f"No decision — 🏠 Home's analysis of {t} is from {when}; ▶ Analyze for today's call"


def test_age_row_boundary_is_strictly_more_than_the_limit():
    assert RELAY_BUNDLE_MAX_AGE_SEC == 1800
    for sec, stale in ((1799, False), (1800, False), (1801, True)):
        b = {"fetched_at": _iso_utc(NOW - _dt.timedelta(seconds=sec))}
        out = bcr.age_row(TICKER, b, NOW)
        assert (out is not None) is stale, sec
    assert out == {"call": "No decision", "tone": "grey", "cell": "⚪ No decision",
                   "why": _stale_why(TICKER, "09:34 ET")}


def test_age_row_accepts_z_suffix_and_an_aware_datetime():
    assert bcr.age_row(TICKER, {"fetched_at": "2026-12-21T15:00:00Z"}, NOW) is None   # 10:00 ET
    aware = NOW - _dt.timedelta(hours=2)
    out = bcr.age_row("x", {"fetched_at": aware}, NOW)
    assert out["why"] == _stale_why("X", "08:05 ET")
    assert bcr.age_row(TICKER, {"fetched_at": NOW - _dt.timedelta(minutes=5)}, NOW) is None


def test_age_row_weekend_visit_names_the_day():
    now = _dt.datetime(2026, 12, 19, 10, 0, tzinfo=_ZET)               # a Saturday
    out = bcr.age_row(TICKER, {"fetched_at": "2026-12-18T20:40:00+00:00"}, now)
    assert out["why"] == _stale_why(TICKER, "Fri Dec 18 15:40 ET")


def test_age_row_late_yesterday_is_fresh_across_midnight():
    now = _dt.datetime(2026, 12, 22, 0, 10, tzinfo=_ZET)
    assert bcr.age_row(TICKER, {"fetched_at": "2026-12-22T04:50:00+00:00"}, now) is None


def test_age_row_spring_forward_day_uses_absolute_instants():
    now = _dt.datetime(2027, 3, 14, 3, 10, tzinfo=_ZET)               # 03:10 EDT = 07:10Z
    assert now.utcoffset() == _dt.timedelta(hours=-4)
    assert bcr.age_row(TICKER, {"fetched_at": "2027-03-14T06:50:00+00:00"}, now) is None
    out = bcr.age_row(TICKER, {"fetched_at": "2027-03-14T06:39:59+00:00"}, now)
    assert out["why"] == _stale_why(TICKER, "01:39 ET")


def test_age_row_fall_back_day_uses_absolute_instants():
    now = _dt.datetime(2026, 11, 1, 1, 20, tzinfo=_ZET, fold=1)       # 01:20 EST = 06:20Z
    assert now.utcoffset() == _dt.timedelta(hours=-5)
    out = bcr.age_row(TICKER, {"fetched_at": "2026-11-01T05:40:00+00:00"}, now)   # 01:40 EDT
    assert out["why"] == _stale_why(TICKER, "01:40 ET")
    assert bcr.age_row(TICKER, {"fetched_at": "2026-11-01T06:00:00+00:00"}, now) is None


def test_age_row_a_stamp_in_the_future_is_fresh():
    assert bcr.age_row(TICKER, {"fetched_at": _iso_utc(NOW + _dt.timedelta(hours=1))}, NOW) is None


@pytest.mark.parametrize("bundle", [
    {}, {"fetched_at": None}, {"fetched_at": "garbage"}, {"fetched_at": ""},
    {"fetched_at": "2026-12-21T10:00:00"},                       # naive string
    {"fetched_at": _dt.datetime(2026, 12, 21, 10, 0)},          # naive datetime
    {"fetched_at": 12345}, None, "bundle", [],
])
def test_age_row_unreadable_stamp_reads_no_readable_time(bundle):
    out = bcr.age_row("newt", bundle, NOW)
    assert out == {"call": "No decision", "tone": "grey", "cell": "⚪ No decision",
                   "why": "No decision — 🏠 Home's analysis of NEWT has no readable time; "
                          "▶ Analyze for today's call"}


@pytest.mark.parametrize("now", [_dt.datetime(2026, 12, 21, 10, 5), None, "now"])
def test_age_row_naive_or_missing_now_reads_no_readable_time(now):
    out = bcr.age_row(TICKER, {"fetched_at": "2026-12-21T15:00:00+00:00"}, now)
    assert "has no readable time" in out["why"]


def test_age_row_texts_carry_no_dollar_or_bold_markup():
    rows = [bcr.age_row(TICKER, {"fetched_at": "2020-01-01T00:00:00+00:00"}, NOW),
            bcr.age_row(TICKER, {}, NOW)]
    for r in rows:
        assert not any(m in r["why"] for m in _BAD_TEXT)


# ── earnings_line ──────────────────────────────────────────────────────────────────────────
_SAT = _dt.date(2026, 12, 19)


def _eb(days, today=_SAT, **over):
    e = None if days is None else (today + _dt.timedelta(days=days)).isoformat()
    return _bundle(earnings=e, **over)


@pytest.mark.parametrize("d", [0, 1, 6, 7])
def test_earnings_line_inside_the_hold_edge_holds_in_check_earningss_own_words(d):
    r = _ee.check_earnings({"earnings_days": d, "bundle": _eb(d)})
    assert r["kind"] == "hold" and r["check"] == "earnings"
    out = bcr.earnings_line(_eb(d), _SAT)
    assert out == {"text": f"No buy until the report is out ({r['reason']})", "tone": "amber"}


def test_earnings_line_today_reads_earnings_today():
    assert bcr.earnings_line(_eb(0), _SAT)["text"] == (
        "No buy until the report is out (earnings today)")


@pytest.mark.parametrize("d", range(0, 15))
def test_earnings_line_hold_parity_with_check_earnings(d):
    kind = (_ee.check_earnings({"earnings_days": d, "bundle": _eb(d)}) or {}).get("kind")
    out = bcr.earnings_line(_eb(d), _SAT)
    assert (out is not None and out["tone"] == "amber") == (kind == "hold")
    assert out is not None                        # 0..14 always says something (hold or window)


def test_earnings_line_beyond_the_hold_edge_inside_the_soon_window_is_a_grey_fact():
    out = bcr.earnings_line(_eb(8), _SAT)
    assert out == {"text": "No earnings hold: the report is 8 days out.", "tone": "grey"}
    assert bcr.earnings_line(_eb(14), _SAT)["text"] == "No earnings hold: the report is 14 days out."
    assert bcr.earnings_line(_eb(15), _SAT) is None


def test_earnings_line_saturday_seven_holds_and_sunday_eight_does_not():
    # `_SAT` + 7 = Sat 2026-12-26 (7 days: held); + 8 = Sun 12-27 (8 days: not held)
    assert bcr.earnings_line(_bundle(earnings="2026-12-26"), _SAT)["tone"] == "amber"
    assert bcr.earnings_line(_bundle(earnings="2026-12-27"), _SAT) == {
        "text": "No earnings hold: the report is 8 days out.", "tone": "grey"}


def test_earnings_line_follows_the_constant_never_a_literal(monkeypatch):
    monkeypatch.setattr(_ee, "EARNINGS_IMMINENT_DAYS", 10)
    assert bcr.earnings_line(_eb(9), _SAT) == {
        "text": "No buy until the report is out (earnings in 9d)", "tone": "amber"}
    assert bcr.earnings_line(_eb(11), _SAT) == {
        "text": "No earnings hold: the report is 11 days out.", "tone": "grey"}


def test_earnings_line_no_date_and_a_passed_date_unstamped():
    assert bcr.earnings_line(_eb(None), _SAT) == {
        "text": "No earnings decision: no earnings date on file", "tone": "grey"}
    assert bcr.earnings_line(_eb(-3), _SAT) == {
        "text": "No earnings decision: the earnings date on file has passed", "tone": "grey"}


def test_earnings_line_stamped_failed_no_date_reported_and_disagreement():
    failed = bcr.earnings_line(_bundle(earnings_resolved={"state": "failed", "reason": "x"}), _SAT)
    assert failed == {"text": "No buy until the earnings date is confirmed: the next earnings "
                              "date couldn't be read", "tone": "amber"}
    assert bcr.earnings_line(_bundle(earnings_resolved={"state": "no_date"}), _SAT) == {
        "text": "No earnings hold: no earnings date announced yet.", "tone": "grey"}
    rep = bcr.earnings_line(_bundle(earnings_resolved={
        "state": "reported", "last_reported": "2026-12-10"}), _SAT)
    assert rep == {"text": "No earnings hold: reported on Thu Dec 10; the next date isn't on "
                           "the calendar yet.", "tone": "grey"}
    dis = bcr.earnings_line(_eb(10, earnings_resolved={
        "state": "date", "date": "2026-12-29",
        "disagree": {"yahoo": "2026-12-29", "fmp": "2026-12-31"}}), _SAT)
    assert dis["tone"] == "grey"
    assert dis["text"].startswith("No earnings hold: the report is 10 days out (Yahoo shows ")
    assert dis["text"].endswith("the earlier date is used).")


def test_earnings_line_is_none_where_there_is_nothing_to_say():
    assert bcr.earnings_line(_etf_bundle(), _SAT) is None
    assert bcr.earnings_line(_bundle(earnings_resolved={"state": "not_applicable"}), _SAT) is None
    for bad in (None, {}, "bundle", 5, []):
        assert bcr.earnings_line(bad, _SAT) is None

    class _Boom(dict):
        def get(self, *a, **k):
            raise RuntimeError("boom")
    assert bcr.earnings_line(_Boom(rec={"label": "Buy"}), _SAT) is None


def test_earnings_line_with_a_decision_skips_what_the_call_already_states():
    def dec(bundle, held=False):
        return _decide(bundle=bundle, book=_held_book() if held else None)
    ok = _eb(10)
    assert bcr.earnings_line(ok, _SAT, decision=dec(ok))["text"] == (
        "No earnings hold: the report is 10 days out.")
    # held name, Hold / Sell label, withheld verdict, crashed decision: no line
    assert bcr.earnings_line(ok, _SAT, decision=dec(ok, held=True)) is None
    for label in ("Hold", "Sell"):
        b = _eb(10, **{}) | {"rec": {"label": label}}
        assert bcr.earnings_line(b, _SAT, decision=dec(b)) is None
    assert bcr.earnings_line(ok, _SAT, decision=dec({})) is None
    assert bcr.earnings_line(ok, _SAT, decision={"decide_crashed": True}) is None
    # the binding hold IS the earnings hold: the call states it, so no second line
    near = _bundle(earnings=(TODAY + _dt.timedelta(days=3)).isoformat())
    d_near = dec(near)
    assert d_near["hold"]["check"] == "earnings"
    assert bcr.earnings_line(near, TODAY, decision=d_near) is None
    unk = _bundle(earnings_resolved={"state": "failed", "reason": "x"})
    d_unk = dec(unk)
    assert d_unk["hold"]["check"] == "earnings_unknown"
    assert bcr.earnings_line(unk, TODAY, decision=d_unk) is None
    # held decision flag unknown (None) is not "not held"
    assert bcr.earnings_line(ok, _SAT, decision={**dec(ok), "held": None}) is None


# ── the three 1800 s literals stay equal ─────────────────────────────────────────────────────
def test_relay_age_limit_equals_load_alls_ttl_and_homes_refresh_comparator():
    tree = shared_tree(_APP)
    load_all = next(n for n in ast.walk(tree)
                    if isinstance(n, ast.FunctionDef) and n.name == "load_all")
    ttls = [k.value.value for d in load_all.decorator_list if isinstance(d, ast.Call)
            for k in d.keywords if k.arg == "ttl"]
    assert ttls == [RELAY_BUNDLE_MAX_AGE_SEC]
    cmps = [n for n in ast.walk(tree) if isinstance(n, ast.Compare)
            and "datetime.fromisoformat(_fat)" in ast.unparse(n.left)]
    assert len(cmps) == 1
    assert isinstance(cmps[0].ops[0], ast.Gt)
    assert cmps[0].comparators[0].value == RELAY_BUNDLE_MAX_AGE_SEC


# ── app.py `_relay_buy_view` (AST) ───────────────────────────────────────────────────────────
def test_relay_buy_view_refuses_a_book_without_its_run_context():
    fn = _relay_fn()
    guards = [n for n in fn.body if isinstance(n, ast.If)
              and ast.unparse(n.test) == "book is not None and run is None"]
    assert len(guards) == 1
    assert isinstance(guards[0].body[0], ast.Raise)
    assert "ValueError" in ast.unparse(guards[0].body[0])
    assert fn.body.index(guards[0]) < min(
        fn.body.index(n) for n in fn.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "_rb_bk" for t in n.targets))


def test_relay_buy_view_reads_the_cross_check_only_when_decide_reads_it():
    fn = _relay_fn()

    def assign(name):
        hits = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
        assert len(hits) == 1, name
        return hits[0]
    need, pc = assign("_rb_needs_pc"), assign("_rb_pc")
    assert need.lineno < pc.lineno
    assert ast.unparse(need.value) == (
        "buy_call_relay.needs_price_check(ticker, bundle, _rb_bk['held_set'])")
    # the fetch sits in one conditional that is None when paused or not needed (never skipped to
    # `price_check=None`: `ticker_input` turns None into the UNCHECKED state)
    assert ("None if _rb_paused or not _rb_needs_pc else _price_xcheck_one(ticker)"
            in ast.unparse(pc.value))
    assert ast.unparse(pc.value).startswith("price_dispute_hold.ticker_input(")

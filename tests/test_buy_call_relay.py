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
from tests._ast_cache import shared_tree
from tests.test_buy_decision import (
    EPOCH, NOW, ROOM, SIZE_OK, TICKER, TODAY, _book, _bundle, _etf_bundle, _held_book, _run,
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


@pytest.mark.parametrize("book", [{"pdf": None, "built_at": "x"}, {}, None, "book", []])
def test_compose_fails_closed_on_a_book_without_group_read_never_open(monkeypatch, book):
    # THE fail-open pin: a surface that builds its own book dict drops the group cap, so
    # compose refuses it rather than state a call the cap never saw.
    rec = _Rec(monkeypatch, {"held": False, "offer_size": False})
    with pytest.raises(ValueError):
        bcr.compose("NEWT", {"rec": {}}, book=book, run=RUN, price_check=PC,
                    size_for=rec.size_for, view_inputs_for=rec.vi_for, budget=BUDGET,
                    today=TODAY, now_et=NOW, epoch=EPOCH)
    assert rec.calls["decide"] == [] and rec.calls["view"] == []


def test_compose_accepts_a_book_whose_group_read_is_none(monkeypatch):
    rec = _Rec(monkeypatch, {"held": False, "offer_size": False})
    out, _ = rec.run(book={"pdf": None, "built_at": "x", "group_read": None})
    assert out["view"] is VIEW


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
        book=book, run=RUN, today=TODAY, now_et=NOW, epoch=EPOCH, price_check=PC)]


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
        withheld_caption="WC", today=TODAY)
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
def _vi_for(d):
    held = isinstance(d, dict) and d.get("held") is True
    return {"act_note": asm.analysis_plan_note(TICKER, bd.plan_kind(d), frozenset(), held=held,
                                               reduce_call=False, surface="research"),
            "sells_checked": True, "reduce_call": False, "stop_breached": False,
            "withheld_line": None, "withheld_caption": None, "sells": frozenset()}


@pytest.mark.parametrize("name,book,bundle", [
    ("not_held", _book(group_read=None), _bundle()),
    ("held", _held_book(group_read=None), _bundle()),
    ("etf_not_held", _book(group_read=None), _etf_bundle()),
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


def test_the_equivalence_fixtures_cover_a_sized_buy_and_a_held_add():
    book = _book(group_read=None)
    d = bd.decide(ticker=TICKER, bundle=_bundle(), sctx=bd.ticker_inputs(
        TICKER, _bundle(), book["pdf"])["sctx"], news_items=None, book=book, run=_run(),
        today=TODAY, now_et=NOW, epoch=EPOCH)
    assert d["held"] is False and d["offer_size"] is True
    h = bd.decide(ticker=TICKER, bundle=_bundle(), sctx={"sector": "Technology",
                                                         "classified": True},
                  news_items=None, book=_held_book(group_read=None), run=_run(),
                  today=TODAY, now_et=NOW, epoch=EPOCH)
    assert h["held"] is True


# ───────────────────────────── row_call ─────────────────────────────────────────────────
def test_row_call_reads_badge_title_and_tone():
    v = {"badge": "Buy today", "tone": "green", "title": "Buy today — 5 shares", "body": "b"}
    assert bcr.row_call(v) == {"call": "Buy today", "why": "Buy today — 5 shares",
                               "tone": "green"}


@pytest.mark.parametrize("v", [None, "a string", 5, [], {}, {"title": "t", "tone": "green"},
                               {"badge": "b", "tone": "green"}, {"badge": "b", "title": "t"}])
def test_row_call_not_analysed_for_anything_unusable(v):
    assert bcr.row_call(v) == {"call": bcr.NOT_ANALYSED_CALL, "why": bcr.NOT_ANALYSED_WHY,
                               "tone": "grey"}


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

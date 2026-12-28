"""A8 ResearchReportPack C2-2b: `research_report_html`, the 📄 Full report's HTML (not wired to any page).

Pinned here: every user-facing text of every ok section is rendered (a new text key in a builder fails
the walk until it is rendered or listed as machine-only); the check icons (a "✓" only for a "pass" row,
a "✗" only for a "hold" row, "—" for every other and any unknown state); Hide values (money-flagged text
is replaced by the mask in grey, never a sign colour; market prices stay); escaping at render time (a
`<script>` or a quote is escaped once; a `javascript:` URL is no link); every CSS selector is scoped
under `.drp`; the chart slot; the download document (never masked, title escaped); garbage in never
raises; the position block is absent for a name you don't hold. No network, no DB, no app.py.
"""
from __future__ import annotations

import html
import logging
import re

import pytest

from stock_analyzer import research_report as rr
from stock_analyzer import research_report_html as rh
from stock_analyzer.report_display import MASK_TEXT
from tests import test_buy_decision as TB
from tests.test_research_evidence import _eb, _held_stop_row, _home
from tests.test_research_evidence_time import (
    BUY1, SELL1, D, _bundle_for, _frame, _sctx_rl, _trades,
)
from tests import test_research_report as R
from tests.test_research_report import HOME_AT, T, _buy_rl, _by_cases, _held_rl, _hold_rl

pytestmark = pytest.mark.fast

AS_OF = D(2026, 12, 18)                      # the session before TB.NOW (Mon Dec 21, 10:05 ET)
# Keys of a builder section that are machine words, not user-facing text (a new text key must be
# rendered or listed here on purpose: an unlisted one fails `_assert_every_text_rendered`):
#   state / key / by / tone / basis / status / leg / saved_state / score_basis / phase_state: codes;
#   as_of / anchor / price_as_of: ISO dates (the day labels are the rendered text);
#   button: the Next step's button code (C2-3 draws the real button); ticker: the strip's own ticker.
MACHINE_KEYS = frozenset({
    "state", "key", "by", "tone", "basis", "status", "leg", "saved_state", "score_basis",
    "phase_state", "as_of", "anchor", "price_as_of", "button", "ticker"})
CORE_SECTIONS = rr.SECTIONS
EV_SECTIONS = rr.EVIDENCE_SECTIONS
SCRIPT = '<script>alert("x")</script>'


# ───────────────────────────── fixtures ─────────────────────────────
def _pair(rl, *, hr=None, trades=None, ticker=T, bundle=None):
    """(core, evidence) built by the real builders for one decision."""
    b = bundle if bundle is not None else _bundle_for(_frame(AS_OF))
    kw = dict(ticker=ticker, bundle=b, now_et=TB.NOW, today=TB.TODAY, home_row=hr,
              home_built_at=HOME_AT if hr is not None else None)
    core = rr.build_core(rl, **kw)
    ev = rr.build_evidence(rl, **kw, trades_df=trades, fund_frame=_frame(AS_OF, step=0.5),
                           index_frame=_frame(AS_OF, step=-0.5))
    return core, ev


def _held_row():
    """Home's row for a held name; its average cost is not the market price the header shows."""
    return _held_stop_row(**{"Avg Cost": 91.25})


def _by(monkeypatch):
    return {by: rl for by, rl in _by_cases(monkeypatch)}


def _scenarios(monkeypatch):
    """name -> (core, evidence): the six decision states the spec names, plus a trade journal."""
    by = _by(monkeypatch)
    book = _trades({**BUY1, "user_thesis": "AI ramp; buy the dip"}, SELL1)
    sctx_buy = _sctx_rl("Technology")
    # today's budget read ok, so the book's money-flagged budget row is a figure the mask must hide
    sctx_buy["book"] = {**sctx_buy["book"], "budget": {**R.BUDGET}}
    held_add = by["add_call"]
    held_add["book"] = {**held_add["book"], "budget": {**R.BUDGET}}
    return {
        "buy": _pair(sctx_buy, trades=book),
        "trend_hold": _pair(_hold_rl(trend=TB.HOLD_S), trades=book),
        "held_add": _pair(held_add, hr=_held_row(), trades=book),
        "held_beside_sale": _pair(by["act_sell"], hr=_held_row(), trades=book),
        "crash": _pair(by["crash"]),
        "withheld": _pair(by["withheld"]),
    }


def _body(core, ev, *, mask=False, **kw):
    return rh.render_body(core, ev, mask=mask, **kw)


def _texts(x):
    """Every non-empty str under `x`, skipping the machine keys."""
    if isinstance(x, str):
        if x.strip():
            yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            if k not in MACHINE_KEYS:
                yield from _texts(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _texts(v)


def _ok_sections(core, ev):
    for name in CORE_SECTIONS:
        if core[name].get("state") == "ok":
            yield name, core[name]
    for name in EV_SECTIONS:
        if ev[name].get("state") == "ok":
            yield name, ev[name]


def _assert_every_text_rendered(core, ev, out):
    for name, sec in _ok_sections(core, ev):
        for text in _texts(sec):
            assert html.escape(text, quote=True) in out, (name, text)


def _money_texts(x):
    """The text of every money-flagged line in a section tree (state "ok" or no state)."""
    if isinstance(x, dict):
        if x.get("money") is True and x.get("state", "ok") == "ok":
            for k in ("text", "line", "reading"):
                if isinstance(x.get(k), str) and x[k].strip():
                    yield x[k]
        for v in x.values():
            yield from _money_texts(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _money_texts(v)


def _nodes(out):
    """The page's text nodes (the stylesheet and the tags dropped), each stripped."""
    body = re.sub(r"<style>.*?</style>", "", out, flags=re.S)
    return {n.strip() for n in re.split(r"<[^>]+>", body) if n.strip()}


def _h3s(out):
    return re.findall(r"<h3>(.*?)</h3>", out)


# ═══════════════ every text is rendered, in the mockup's order ═══════════════
def test_every_state_renders_the_decision_and_every_ok_text(monkeypatch):
    for name, (core, ev) in _scenarios(monkeypatch).items():
        out = _body(core, ev)
        assert core["decision"]["state"] == "ok", name
        assert html.escape(core["decision"]["title"], quote=True) in out, name
        _assert_every_text_rendered(core, ev, out)


def test_the_walk_really_covers_money_and_evidence_sections(monkeypatch):
    sc = _scenarios(monkeypatch)
    core, ev = sc["held_add"]
    ok = {name for name, _ in _ok_sections(core, ev)}
    assert {"position", "risk", "book", "checks", "exit_plan", "history", "score_parts",
            "news", "move", "stretch", "levels", "fundamentals", "analysts", "as_of"} <= ok
    assert list(_money_texts(core["risk"])) and list(_money_texts(ev["position"]))


def test_the_sections_come_in_the_mockups_order(monkeypatch):
    fallback = {"position": "Your position", "checks": "Checks behind the decision",
                "change": "What would change the call", "score_parts": "What the score is made of",
                "levels": "Price levels", "exit_plan": "The exit plan", "book": "Against your book",
                "news": "News and sentiment", "fundamentals": "Fundamentals and valuation",
                "analysts": "Analyst view", "history": "Your history in NEWT"}
    order = ("position", "checks", "change", "score_parts", "levels", "exit_plan", "book", "news",
             "fundamentals", "analysts", "history")
    core, ev = _scenarios(monkeypatch)["held_add"]
    out = _body(core, ev, chart_html="<div>CHART</div>")
    want = ["Price chart", "The move in context"]
    for name in order:
        sec = core.get(name) if name in core else ev[name]
        want.append(sec["title"] if sec["state"] == "ok" and sec.get("title") else fallback[name])
    want.append("Next step")
    assert _h3s(out) == [html.escape(w, quote=True) for w in want]
    # the strip and the decision banner come first, the as-of line between them
    assert out.index('class="strip"') < out.index('class="asof"') < out.index('class="banner')


def test_a_section_that_is_not_ok_is_its_heading_and_one_muted_why():
    core = {"ticker": "X", "checks": {"state": "unavailable", "why": "W <b>&"},
            "change": {"state": "not_applicable", "why": None}, "book": "not a dict"}
    out = _body(core, {})
    assert "<h3>Checks behind the decision</h3><p class=\"muted\">W &lt;b&gt;&amp;</p>" in out
    assert "<h3>What would change the call</h3><p class=\"muted\">This section couldn&#x27;t be built.</p>" in out
    assert "<h3>Against your book</h3><p class=\"muted\">This section couldn&#x27;t be built.</p>" in out
    assert "<h3>Next step</h3><p class=\"muted\">This section couldn&#x27;t be built.</p>" in out


def test_the_position_block_is_absent_for_a_name_you_dont_hold(monkeypatch):
    sc = _scenarios(monkeypatch)
    for name in ("buy", "trend_hold", "crash"):
        core, ev = sc[name]
        assert ev["position"]["state"] == "not_applicable", name
        assert "Your position" not in _body(core, ev), name
    core, ev = sc["held_add"]
    assert "<h3>Your position</h3>" in _body(core, ev)


def test_an_unreadable_position_still_shows_its_heading_and_why():
    ev = {"position": {"state": "unavailable", "why": "your holdings couldn't be read"}}
    out = _body({}, ev)
    assert "<h3>Your position</h3>" in out and "your holdings couldn&#x27;t be read" in out
    assert "<h3>Your position</h3>" in _body({}, {})        # a missing section is unbuilt, not held-less


def test_the_next_step_text_renders_but_the_button_code_does_not(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    assert core["next_step"]["button"]
    out = _body(core, ev)
    assert html.escape(core["next_step"]["text"], quote=True) in out
    assert "<button" not in out and f'>{core["next_step"]["button"]}<' not in out


def test_no_chart_heading_without_chart_html_and_a_given_one_appears_verbatim_once(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    assert "Price chart" not in _body(core, ev)
    assert "Price chart" not in _body(core, ev, chart_html="  ")
    frag = '<div id="plotly-1" data-x="a&b"><b>CHART</b></div>'
    out = _body(core, ev, chart_html=frag)
    assert out.count(frag) == 1 and "<h3>Price chart</h3>" in out


# ═══════════════ A8 C3: the chart's why and notes, and the head / tail split ═══════════════
def _inner(fragment):
    """The `drp` div's content of one fragment (the stylesheet and the wrapper dropped)."""
    pre = f"<style>{rh._CSS}</style>" + '<div class="drp">'
    assert fragment.startswith(pre) and fragment.endswith("</div>")
    return fragment[len(pre):-len("</div>")]


def test_c3_no_chart_no_why_is_the_plain_body_and_equals_the_two_halves_joined(monkeypatch):
    core, ev = _scenarios(monkeypatch)["held_add"]
    plain = _body(core, ev)
    assert plain == _body(core, ev, chart_html=None, chart_why=None, chart_notes=())
    assert "Price chart" not in plain
    head, tail = rh.render_body_parts(core, ev, mask=False)
    heading = "<h3>Price chart</h3>"
    assert _inner(head).endswith(heading)
    assert f"<style>{rh._CSS}</style>" + f'<div class="drp">{_inner(head)[:-len(heading)]}{_inner(tail)}</div>' == plain


def test_c3_head_and_tail_carry_render_bodys_sections_in_its_order(monkeypatch):
    for name, (core, ev) in _scenarios(monkeypatch).items():
        whole = _body(core, ev, chart_html="<div>CHART</div>")
        head, tail = rh.render_body_parts(core, ev, mask=False)
        assert _h3s(head) + _h3s(tail) == _h3s(whole), name
        assert _h3s(head)[-1] == "Price chart", name
        assert _inner(head) + _inner(tail) == _inner_whole_without_chart(whole), name
        masked_whole = _body(core, ev, mask=True, chart_html="<div>CHART</div>")
        mh, mt = rh.render_body_parts(core, ev, mask=True)
        assert _inner(mh) + _inner(mt) == _inner_whole_without_chart(masked_whole), name


def _assert_balanced(out, where):
    """Every table / tr / div opens and closes the same number of times, and every `<tr` sits inside a table."""
    for tag in ("table", "tr", "div", "td", "th"):
        opens = len(re.findall(rf"<{tag}[\s>]", out))
        closes = len(re.findall(rf"</{tag}>", out))
        assert opens == closes, (where, tag, opens, closes)
    depth = 0
    for m in re.finditer(r"<(/?)(table|tr)[\s>]", out):
        if m.group(2) == "table":
            depth += -1 if m.group(1) else 1
            assert depth >= 0, where
        else:
            assert depth > 0, (where, "a <tr outside any <table")


def test_every_render_has_balanced_tables_rows_and_divs_and_every_row_sits_in_a_table(monkeypatch):
    sc = _scenarios(monkeypatch)
    for name, (core, ev) in sc.items():
        chart = "<div>CHART</div>"
        _assert_balanced(_body(core, ev, chart_html=chart), (name, "body"))
        _assert_balanced(_body(core, ev, mask=True, chart_html=chart), (name, "masked body"))
        head, tail = rh.render_body_parts(core, ev, mask=False)
        _assert_balanced(head, (name, "head"))
        _assert_balanced(tail, (name, "tail"))
        _assert_balanced(rh.render_document(core, ev, chart_html=chart, title="T"), (name, "document"))
    assert "<table" in _body(*sc["held_add"])


def test_the_score_section_pillar_rows_sit_inside_a_table(monkeypatch):
    core, ev = _scenarios(monkeypatch)["held_add"]
    sec = ev["score_parts"] if "score_parts" in ev else core["score_parts"]
    assert sec["state"] == "ok" and sec.get("pillars")
    out = _body(core, ev)
    start = out.index("<h3>", out.index(html.escape(sec["title"], quote=True)) - 4) if sec.get("title") else \
        out.index("<h3>What the score is made of</h3>")
    chunk = out[start:]
    chunk = chunk[:chunk.index("</table>") + len("</table>")]
    assert chunk.count("<table>") == 1 and chunk.index("<table>") < chunk.index("<th>Pillar</th>")
    first = sec["pillars"][0]
    assert html.escape(first["label"], quote=True) in chunk


def _inner_whole_without_chart(whole):
    return _inner(whole).replace('<div class="chart"><div>CHART</div></div>', "")


def test_c3_a_chart_shows_its_notes_as_muted_lines_after_it(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    out = _body(core, ev, chart_html="<div>CHART</div>", chart_notes=("No 200-day average: X has 9 sessions.", "b"))
    assert ('<div class="chart"><div>CHART</div></div><p class="muted">No 200-day average: X has 9 sessions.</p>'
            '<p class="muted">b</p><h3>The move in context</h3>') in out


def test_c3_a_chart_that_couldnt_be_drawn_is_its_heading_one_muted_line_and_the_notes(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    out = _body(core, ev, chart_why="NEWT's prices couldn't be read", chart_notes=("n1",))
    assert ("<h3>Price chart</h3><p class=\"muted\">The price chart couldn&#x27;t be drawn: "
            "NEWT&#x27;s prices couldn&#x27;t be read.</p><p class=\"muted\">n1</p>") in out
    assert 'class="chart"' not in out
    # a chart in hand wins over a why
    both = _body(core, ev, chart_html="<div>CHART</div>", chart_why="W")
    assert "couldn&#x27;t be drawn" not in both and both.count("<div>CHART</div>") == 1


def test_c3_the_popup_halves_put_the_why_in_the_head_and_the_notes_in_the_tail(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    head, tail = rh.render_body_parts(core, ev, mask=False, chart_why="the clock couldn't be read",
                                      chart_notes=("n1", "n2"))
    assert _inner(head).endswith('<h3>Price chart</h3><p class="muted">The price chart couldn&#x27;t be '
                                 'drawn: the clock couldn&#x27;t be read.</p>')
    assert "n1" not in head and _inner(tail).startswith('<p class="muted">n1</p><p class="muted">n2</p>'
                                                      '<h3>The move in context</h3>')
    assert "couldn&#x27;t be drawn" not in tail


def test_c3_the_chart_why_and_notes_are_escaped_in_every_entry_point(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    for out in (_body(core, ev, chart_why=SCRIPT, chart_notes=(SCRIPT,)),
                _body(core, ev, chart_html="<div>C</div>", chart_notes=(SCRIPT,)),
                rh.render_document(core, ev, chart_why=SCRIPT, chart_notes=(SCRIPT,), title="t"),
                "".join(rh.render_body_parts(core, ev, mask=False, chart_why=SCRIPT, chart_notes=(SCRIPT,)))):
        assert "<script" not in out.lower()
        assert html.escape(SCRIPT, quote=True) in out


def test_c3_the_document_carries_the_chart_notes_and_the_why():
    doc = rh.render_document({}, {}, chart_html="<div>CHART</div>", chart_notes=("note one",), title="t")
    assert doc.count("<div>CHART</div>") == 1 and "note one" in doc
    doc = rh.render_document({}, {}, chart_why="why one", title="t")
    assert "The price chart couldn&#x27;t be drawn: why one." in doc


def test_c3_render_body_parts_never_raises():
    for g in _GARBAGE:
        for mask in (False, True):
            head, tail = rh.render_body_parts(g, g, mask=mask, chart_why=g, chart_notes=g)
            assert isinstance(head, str) and isinstance(tail, str)
    head, tail = rh.render_body_parts(None, None, mask=True)
    assert "couldn&#x27;t be built" in head + tail


def test_c3_a_failing_half_falls_back_alone(monkeypatch, caplog):
    core, ev = _scenarios(monkeypatch)["buy"]
    monkeypatch.setattr(rh, "_tail_parts", lambda *a, **k: 1 / 0)
    with caplog.at_level(logging.WARNING):
        head, tail = rh.render_body_parts(core, ev, mask=False)
    assert tail == rh._fallback_fragment() and head.startswith("<style>") and "Price chart" in head


# ═══════════════ the no-false-pass icons ═══════════════
def _icon_rows(states):
    rows = [{"key": f"k{i}", "label": f"L{i}", "state": s, "reading": f"R{i}", "clears_when": None}
            for i, s in enumerate(states)]
    core = {"checks": {"state": "ok", "why": None, "rows": rows}}
    out = _body(core, {})
    cells = re.findall(r'<tr><td>L(\d+)</td><td class="([a-z]+)"[^>]*>([^<]*)</td>', out)
    return {int(i): (cls, glyph) for i, cls, glyph in cells}, out


def test_the_row_state_order_the_icons_rely_on():
    assert rr.ROW_STATES[0] == "pass" and rr.ROW_STATES[1] == "hold"


def test_only_a_pass_row_gets_a_check_and_only_a_hold_a_cross():
    states = [*rr.ROW_STATES, "something_new", None, "", "PASS", ["pass"], 7]
    got, out = _icon_rows(states)
    for i, s in enumerate(states):
        want = ("ok", "✓") if s == "pass" else ("no", "✗") if s == "hold" else ("na", "—")
        assert got[i] == want, (s, got[i])
    assert out.count("✓") == 1 and out.count("✗") == 1


def test_no_check_mark_anywhere_without_a_pass_row():
    states = [s for s in rr.ROW_STATES if s != "pass"] + ["unknown"]
    _got, out = _icon_rows(states)
    assert "✓" not in out


def test_the_check_marks_on_the_page_equal_the_pass_rows(monkeypatch):
    for name, (core, ev) in _scenarios(monkeypatch).items():
        passes = sum(1 for r in core["checks"].get("rows", []) if r["state"] == "pass")
        g40 = ev["stretch"].get("g40") if ev["stretch"]["state"] == "ok" else None
        passes += 1 if isinstance(g40, dict) and g40.get("state") == "pass" else 0
        assert _body(core, ev).count("✓") == passes, name


def test_a_hold_row_names_what_clears_it():
    core = {"checks": {"state": "ok", "why": None, "rows": [
        {"key": "trend", "label": "S&P 500 trend", "state": "hold", "reading": "Weakening",
         "clears_when": "the first Steady close"}]}}
    out = _body(core, {})
    assert "<td>the first Steady close</td>" in out and "S&amp;P 500 trend" in out


def test_book_rows_are_plain_only_when_ok_else_a_dash_and_the_text_muted():
    core = {"book": {"state": "ok", "why": None, "rows": [
        {"key": "a", "label": "Sector weight", "state": "ok", "text": "Tech is 18.2%", "money": False},
        {"key": "b", "label": "Book beta", "state": "unread", "text": "couldn't be read",
         "money": False},
        {"key": "c", "label": "Odd", "state": "mystery", "text": "who knows", "money": False}]}}
    out = _body(core, {})
    assert "<b>Sector weight:</b> Tech is 18.2%" in out
    assert '<b>Book beta:</b> — <span class="muted">couldn&#x27;t be read</span>' in out
    assert '<b>Odd:</b> — <span class="muted">who knows</span>' in out


# ═══════════════ Hide values ═══════════════
def test_masked_money_text_is_gone_and_the_mask_is_there(monkeypatch):
    core, ev = _scenarios(monkeypatch)["held_add"]
    money = list(_money_texts(core)) + list(_money_texts(ev))
    assert len(money) >= 8
    shown, hidden = _nodes(_body(core, ev, mask=False)), _nodes(_body(core, ev, mask=True))
    for text in money:
        e = html.escape(text, quote=True)
        assert e in shown, text
        assert e not in hidden, text
    assert MASK_TEXT not in shown and MASK_TEXT in hidden


def test_a_masked_line_keeps_its_label_and_market_prices_stay(monkeypatch):
    core, ev = _scenarios(monkeypatch)["held_add"]
    hidden = _body(core, ev, mask=True)
    for label in ("Shares", "Average cost", "Value", "Profit / loss", "Dollar loss at the stop:",
                  "Today&#x27;s budget:"):
        assert label in hidden, label
    prices = ["$130.00"] + [ev["levels"][k] for k in ("above", "below")] \
        + [ev["position"]["rows"][5]["text"]]
    assert ev["position"]["rows"][5]["key"] == "stop"
    for text in prices:
        assert html.escape(text, quote=True) in hidden, text
    assert re.search(r'<span>\$\d', hidden)                # the header price is a market price


def test_a_masked_pnl_carries_no_green_or_red_but_an_unmasked_one_does(monkeypatch):
    core, ev = _scenarios(monkeypatch)["held_add"]
    cell = r"<td[^>]*>Profit / loss</td><td([^>]*)>(.*?)</td>"
    shown = re.search(cell, _body(core, ev, mask=False)).groups()
    hidden = re.search(cell, _body(core, ev, mask=True)).groups()
    assert 'class="pos"' in shown[0]
    assert hidden[0] == "" and hidden[1] == rh._mask_span() and "pos" not in hidden[1]
    # nothing in the masked position block is coloured: a colour would reveal a gain or a loss
    block = _body(core, ev, mask=True)
    block = block[block.index("<h3>Your position</h3>"):block.index("<h3>Checks behind")]
    assert 'class="pos"' not in block and 'class="neg"' not in block


def test_masking_covers_history_episodes_and_the_last_exit(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    h = ev["history"]
    assert h["state"] == "ok" and h["last_exit"] is not None
    money = [e["text"] for e in h["episodes"] if e["money"]] + [h["last_exit"]["text"]] \
        + [r["text"] for r in h["rows"] if r["money"]]
    assert len(money) >= 3
    hidden_out = _body(core, ev, mask=True)
    hidden = _nodes(hidden_out)
    for text in money:
        assert html.escape(text, quote=True) not in hidden, text
    hidden = hidden_out
    # the user's own words at the buy stay; the label of a masked row stays
    assert "AI ramp; buy the dip" in hidden and "Net realized:" in hidden


def test_a_money_flagged_check_row_is_masked_too():
    core = {"checks": {"state": "ok", "why": None, "rows": [
        {"key": "budget", "label": "Today's budget", "state": "pass", "reading": "$1,234 left",
         "clears_when": None, "money": True}]}}
    assert "$1,234 left" in _body(core, {}, mask=False)
    out = _body(core, {}, mask=True)
    assert "$1,234" not in out and MASK_TEXT in out and "✓" in out


def test_a_failure_note_on_a_money_row_is_shown_as_written_not_masked():
    core = {"book": {"state": "ok", "why": None, "rows": [
        {"key": "budget", "label": "Today's budget", "state": "unread",
         "text": "today's new-position budget couldn't be read", "money": True}]}}
    out = _body(core, {}, mask=True)
    assert "couldn&#x27;t be read" in out and MASK_TEXT not in out


# ═══════════════ escaping ═══════════════
def test_a_script_ticker_headline_and_thesis_render_escaped(monkeypatch):
    heads = [{"headline": f'{SCRIPT} "q"', "score": 0.1, "label": "Positive",
              "url": "javascript:alert(1)"},
             {"headline": "Fine news", "score": 0.0, "label": "Neutral",
              "url": 'https://x.example/?a="b"&c=<d>'}]
    book = _trades({**BUY1, "user_thesis": f'{SCRIPT} "why"'}, SELL1)
    core, ev = _pair(_buy_rl(), trades=book, ticker="<b>x</b>",
                     bundle=_eb(headlines=heads))
    for mask in (False, True):
        out = _body(core, ev, mask=mask)
        assert "<script" not in out.lower() and "<b>x</b>" not in out
        assert "&lt;B&gt;X&lt;/B&gt;" in out                  # the ticker, upper-cased and escaped
        assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in out
        assert 'href="javascript' not in out
    news = out[out.index("<h3>Headlines</h3>"):out.index("<h3>Company figures</h3>")]
    assert news.count("<a ") == 1
    assert 'href="https://x.example/?a=&quot;b&quot;&amp;c=&lt;d&gt;" target="_blank" ' \
           'rel="noopener noreferrer"' in news


def test_only_http_and_https_urls_become_links():
    def news(url):
        sec = {"state": "ok", "why": None, "title": "Headlines", "empty": None, "unrelated": None,
               "rows": [{"headline": "H", "label": "Neutral", "url": url, "publisher": None,
                         "when": None}]}
        return _body({}, {"news": sec})
    for bad in ("javascript:alert(1)", "data:text/html,x", "ftp://x/y", "//x/y", "https://", "x", "",
                None, 5, " JAVASCRIPT:alert(1)"):
        assert "<a " not in news(bad), bad
    assert '<a href="https://x/1"' in news("https://x/1")
    assert '<a href="HTTP://x/1"' in news("HTTP://x/1")


def test_a_builder_text_is_escaped_exactly_once():
    core = {"ticker": "X", "decision": {"state": "ok", "why": None, "badge": "B&B", "tone": "green",
                                         "title": "S&P 500 <weak>", "body": "a &amp; b", "source": "s",
                                         "caption": None, "by": "buy"}}
    out = _body(core, {})
    assert "S&amp;P 500 &lt;weak&gt;" in out and "a &amp;amp; b" in out and "&amp;amp;P" not in out
    assert "B&amp;B" in out


def test_no_script_tag_anywhere_in_any_state(monkeypatch):
    for name, (core, ev) in _scenarios(monkeypatch).items():
        for mask in (False, True):
            assert "<script" not in _body(core, ev, mask=mask).lower(), name
        assert "<script" not in rh.render_document(core, ev, title="t").lower(), name


def test_no_markdown_is_processed_a_double_star_and_a_dollar_render_as_they_come():
    core = {"book": {"state": "ok", "why": None, "rows": [
        {"key": "a", "label": "L", "state": "ok", "text": "**bold** $5 and $6", "money": False}]}}
    out = _body(core, {})
    assert "**bold** $5 and $6" in out and "<strong>" not in out and "\\$" not in out


# ═══════════════ the scoped stylesheet ═══════════════
def test_every_css_selector_is_scoped_under_the_wrapper_class(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    out = _body(core, ev)
    css = re.search(r"<style>(.*?)</style>", out, re.S).group(1)
    assert "@" not in css and ":root" not in css
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    assert len(rules) > 20
    for selector, _decls in rules:
        for sel in selector.split(","):
            assert sel.strip().startswith(".drp"), sel
    assert out.count("<style>") == 1 and out.rstrip().endswith("</div>")
    assert '<div class="drp">' in out
    assert all(s.strip() not in ("body", "html", "*", "table", "h3") for s, _ in rules)


# ═══════════════ the download document ═══════════════
def test_the_document_is_complete_never_masked_and_escapes_its_title(monkeypatch):
    core, ev = _scenarios(monkeypatch)["held_add"]
    doc = rh.render_document(core, ev, title='<b>"NEWT" report</b>')
    assert doc.startswith("<!DOCTYPE html>") and '<meta charset="utf-8">' in doc
    assert "<title>&lt;b&gt;&quot;NEWT&quot; report&lt;/b&gt;</title>" in doc
    assert "background:#" in doc and doc.rstrip().endswith("</html>")
    assert MASK_TEXT not in doc
    for text in list(_money_texts(core)) + list(_money_texts(ev)):
        assert html.escape(text, quote=True) in doc, text
    css = re.search(r"<style>(.*?)</style>", doc, re.S).group(1)
    for selector, _decls in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        assert all(s.strip().startswith(".drp") for s in selector.split(","))
    assert doc.count('<div class="drp">') == 1


def test_the_document_carries_the_chart_once():
    doc = rh.render_document({}, {}, chart_html="<div>CHART</div>", title="t")
    assert doc.count("<div>CHART</div>") == 1
    assert "Price chart" not in rh.render_document({}, {}, title="t")


# ═══════════════ never raises ═══════════════
_GARBAGE = (None, {}, [], "x", "", 3, -1.5, float("nan"), True, object(), (1, 2), {"state": "ok"},
            {"state": "ok", "rows": "x", "pillars": 5, "lines": None, "columns": 1},
            {"state": "ok", "rows": [1, None, "x", {"cells": "y"}], "pillars": [3, {"lifts": [4]}]})


def test_garbage_in_never_raises_and_says_it_couldnt_be_built():
    out = rh.render_body(None, None, mask=True)
    assert out.count("couldn&#x27;t be built") >= 8
    assert rh.render_body({}, {}, mask=False).startswith("<style>")
    for g in _GARBAGE:
        for mask in (False, True):
            assert isinstance(rh.render_body(g, g, mask=mask), str)
            assert isinstance(rh.render_body({s: g for s in CORE_SECTIONS},
                                             {s: g for s in EV_SECTIONS}, mask=mask), str)
        assert isinstance(rh.render_document(g, g, chart_html=g, title=g), str)
    assert isinstance(rh.render_body({"checks": "a str", "decision": 5}, {"move": "x"}, mask=None), str)


def test_a_section_that_cannot_be_rendered_is_unbuilt_and_leaves_the_others(monkeypatch, caplog):
    core, ev = _scenarios(monkeypatch)["buy"]
    monkeypatch.setattr(rh, "_checks_body", lambda s, m: 1 / 0)
    with caplog.at_level(logging.WARNING, logger=rh.__name__):
        out = _body(core, ev)
    assert "<h3>Checks behind the decision</h3><p class=\"muted\">This section couldn&#x27;t be built.</p>" in out
    assert "<h3>What would change the call</h3>" in out
    assert any("Checks behind the decision" in r.getMessage() for r in caplog.records)


def test_a_total_failure_is_one_unbuilt_line_and_a_logged_warning(monkeypatch, caplog):
    monkeypatch.setattr(rh, "_content", lambda *a: 1 / 0)
    with caplog.at_level(logging.WARNING, logger=rh.__name__):
        body = rh.render_body({}, {}, mask=False)
        doc = rh.render_document({}, {}, title="T")
    assert body == '<div class="drp"><p>The report couldn&#x27;t be built.</p></div>'
    assert "The report couldn&#x27;t be built." in doc and doc.startswith("<!DOCTYPE html>")
    assert len([r for r in caplog.records if r.exc_info]) == 2


# ═══════════════ the header: a plain number and the decision's own badge ═══════════════
def test_the_composite_is_a_plain_number_with_no_verdict_word(monkeypatch):
    core, ev = _scenarios(monkeypatch)["buy"]
    out = _body(core, ev)
    strip = out[out.index('class="strip"'):out.index('class="asof"')]
    score = core["header"]["score"]
    assert f"{score:.1f}/100" in strip
    assert html.escape(core["decision"]["badge"], quote=True) in strip
    after = strip.split("</span>")                           # the score span has no verdict or icon
    span = next(s for s in after if "/100" in s)
    assert re.fullmatch(r'<span class="score"[^>]*>[\d.]+/100', span)
    assert core["header"]["score_basis"] and "t-green" in strip


def test_a_withheld_verdict_shows_no_number_and_a_grey_decision(monkeypatch):
    core, ev = _scenarios(monkeypatch)["withheld"]
    assert core["header"]["score"] is None
    out = _body(core, ev)
    assert "/100" not in out
    assert 'class="chip t-grey"' in out and 'class="banner t-grey"' in out


def test_the_tone_class_is_whitelisted_never_the_builders_text():
    core = {"decision": {"state": "ok", "why": None, "badge": "B", "tone": '"><script>', "title": "T",
                         "body": "", "source": None, "caption": None, "by": "buy"}}
    out = _body(core, {})
    assert 'class="chip t-grey"' in out and "<script" not in out


# ═══════════════ review notes (2026-12-27): the book's budget and group rows, a masked rung ═══════════════
def test_the_books_ok_budget_row_is_a_figure_and_the_mask_hides_it(monkeypatch):
    sc = _scenarios(monkeypatch)
    for name in ("buy", "held_add"):
        core, ev = sc[name]
        row = next(r for r in core["book"]["rows"] if r["key"] == "budget")
        assert row["state"] == "ok" and row["money"] is True and "$1,234 left today" in row["text"], name
        assert row["text"] in list(_money_texts(core["book"])), name
        assert html.escape(row["text"], quote=True) in _body(core, ev), name
        masked = _body(core, ev, mask=True)
        assert "left today" not in masked, name
        assert (f'<b>{html.escape(row["label"])}:</b> <span class="muted">{html.escape(MASK_TEXT)}</span>'
                in masked), name


def test_a_book_group_pass_or_hold_is_plain_text_and_the_rest_one_dash():
    sec = {"state": "ok", "rows": [
        {"key": "group", "label": "G1", "state": "pass", "text": "clear text", "money": False},
        {"key": "group", "label": "G2", "state": "hold", "text": "hold text", "money": False},
        {"key": "group", "label": "G3", "state": "not_wired", "text": "—", "money": False},
        {"key": "group", "label": "G4", "state": "unread", "text": "it couldn't", "money": False}]}
    out = rh._book_body(sec, False)
    assert "<li><b>G1:</b> clear text</li>" in out
    assert "<li><b>G2:</b> hold text</li>" in out
    assert "<li><b>G3:</b> —</li>" in out
    assert '<li><b>G4:</b> — <span class="muted">it couldn&#x27;t</span></li>' in out


def test_a_masked_rung_keeps_its_reached_fact():
    reached = "reached: the highest completed close the stop counts is $120.00"
    sec = {"rungs": [{"label": "R1", "text": "rung figure $97.50", "money": True, "reached": True,
                      "reached_text": reached}], "lines": []}
    masked = rh._exit_body(sec, True)
    assert "rung figure" not in masked and html.escape(MASK_TEXT) in masked
    assert html.escape(reached, quote=True) in masked
    assert "rung figure $97.50" in rh._exit_body(sec, False)

"""The 📄 Full report as HTML (A8 ResearchReportPack C2-2b; the look is the owner-approved mockup
``docs/mockups/research-report-pack.html`` revision 2, minus its mockup-only parts).

Pure display: this module RELAYS what ``research_report.build_core`` and ``build_evidence`` return and
decides nothing. Two entry points:

* ``render_body(core, evidence, *, mask, chart_html=None)``: a ``<style>`` block plus one ``<div
  class="drp">``, the fragment ``st.html`` draws inside the popup. Every CSS rule is scoped under
  ``.drp`` (``st.html`` renders into the app's own page, so an unscoped rule would restyle the app).
* ``render_body_parts(core, evidence, *, mask, chart_why=None, chart_notes=())``: the same fragment as
  a ``(head, tail)`` pair split at the chart, for the popup (plotly draws between the halves).
* ``render_document(core, evidence, *, chart_html=None, title)``: a complete ``<!DOCTYPE html>``
  document for the download (never masked: the download is the owner's own file).

``render_body`` and ``render_document`` also take ``chart_why`` (why the chart couldn't be drawn) and
``chart_notes`` (muted lines under the chart); both are escaped.

Rules (each test-pinned):

* No-false-pass icons: a check row shows "✓" only for the ``research_report.ROW_STATES`` state "pass"
  and "✗" only for "hold"; every other state (unread, not_reached, not_run, not_wired, lane) and any
  unknown or missing state shows "—". A book row is plain text only in state "ok", else "—" plus its text.
* Escaping at render time: every builder text goes through ``html.escape`` exactly once, here (the
  builder writes plain strings). A link is an ``<a>`` only for an http(s) URL. No ``<script>``.
* Hide values: a row, field, episode or line carrying ``"money": True`` (state "ok") shows
  ``report_display.MASK_TEXT`` in place of its text, in grey, never a green / red sign colour. Market
  prices and percentages of the price are never masked. A masked line keeps its label. A line that
  isn't in state "ok" is a failure note, not a figure, and shows as written.
* Every user-facing text field of an ok section is rendered; a section that is not ok shows its heading
  and one muted line with its ``why``.
* ``chart_html`` is app-generated and inserted verbatim (never escaped); None with no ``chart_why``
  means no chart section.
* Never raises: any failure is a one-line "couldn't be built" fragment, logged.
"""
from __future__ import annotations

import html
import logging
import math
from urllib.parse import urlparse

from stock_analyzer.report_display import MASK_TEXT
from stock_analyzer.research_report import ROW_STATES

_log = logging.getLogger(__name__)

# The two row states that get an icon of their own; the order of ROW_STATES is pinned by a test
# (the state names are never retyped here, so a renamed state can't keep a stale icon).
_PASS, _HOLD = ROW_STATES[0], ROW_STATES[1]
_ICONS = {_PASS: ("✓", "ok"), _HOLD: ("✗", "no")}
_NO_ICON = ("—", "na")

_UNBUILT = "This section couldn't be built."
_REPORT_UNBUILT = "The report couldn't be built."
_TONES = frozenset({"green", "amber", "red", "grey"})
_NEWS_ICONS = {"Positive": "🟢", "Negative": "🔴", "Neutral": "⚪"}
_SIGN_KEYS = frozenset({"pnl", "pnl_pct", "net_realized"})

# One scoped stylesheet. The palette is a set of custom properties on `.drp` itself (no `:root`).
_CSS = """
.drp { --panel:#161a23; --line:#2a3040; --txt:#e5e7eb; --dim:#9ca3af; --dimmer:#6b7280; --green:#22c55e; --amber:#f59e0b; --red:#ef4444; --grey:#9ca3af; --blue:#60a5fa; --gold:#fbbf24; color:var(--txt); font:14px/1.5 "Source Sans Pro",Segoe UI,Arial,sans-serif; }
.drp * { box-sizing:border-box; }
.drp .strip { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.drp .tk { color:var(--gold); font-weight:700; font-size:16px; }
.drp .score { color:var(--dim); font-size:13px; }
.drp .chip { padding:2px 10px; border-radius:10px; font-size:12px; font-weight:700; border:1px solid; }
.drp .chip.t-green { color:var(--green); border-color:var(--green); background:#22c55e22; }
.drp .chip.t-amber { color:var(--amber); border-color:var(--amber); background:#f59e0b22; }
.drp .chip.t-red { color:var(--red); border-color:var(--red); background:#ef444422; }
.drp .chip.t-grey { color:var(--grey); border-color:var(--grey); background:#9ca3af22; }
.drp .asof { color:var(--dimmer); font-size:12px; margin-top:4px; }
.drp .banner { padding:12px 14px; border-radius:8px; margin:12px 0 6px; border-left:5px solid; }
.drp .banner b { font-size:15px; }
.drp .banner .body { color:#ccc; font-size:13px; margin-top:2px; }
.drp .banner.t-green { background:#22c55e18; border-color:var(--green); }
.drp .banner.t-green b { color:var(--green); }
.drp .banner.t-amber { background:#f59e0b18; border-color:var(--amber); }
.drp .banner.t-amber b { color:var(--amber); }
.drp .banner.t-red { background:#ef444418; border-color:var(--red); }
.drp .banner.t-red b { color:var(--red); }
.drp .banner.t-grey { background:#9ca3af18; border-color:var(--grey); }
.drp .banner.t-grey b { color:var(--grey); }
.drp .banner.t-neu { background:#60a5fa12; border-color:var(--blue); }
.drp .src { color:var(--dimmer); font-size:12px; }
.drp h3 { font-size:14px; margin:22px 0 8px; color:#f3f4f6; border-bottom:1px solid var(--line); padding-bottom:4px; }
.drp .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
.drp .card { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:10px 12px; }
.drp .card h4 { margin:0 0 6px; font-size:13px; color:#e5e7eb; }
.drp table { width:100%; border-collapse:collapse; font-size:13px; }
.drp th, .drp td { text-align:left; padding:5px 8px; border-bottom:1px solid #222838; vertical-align:top; }
.drp th { color:var(--dim); font-weight:600; font-size:12px; }
.drp .ok { color:var(--green); font-weight:700; }
.drp .no { color:var(--red); font-weight:700; }
.drp .na { color:var(--grey); font-weight:700; }
.drp .pos { color:var(--green); }
.drp .neg { color:var(--red); }
.drp .bar { height:6px; background:#222838; border-radius:3px; overflow:hidden; margin-top:3px; }
.drp .bar i { display:block; height:100%; background:var(--blue); }
.drp .muted { color:var(--dim); }
.drp .small { font-size:12px; }
.drp ul.facts { margin:4px 0 0 18px; padding:0; }
.drp ul.facts li { margin:2px 0; }
.drp .hl { margin:3px 0; font-size:13px; }
.drp .hl a { color:var(--blue); text-decoration:none; }
.drp p { margin:4px 0; }
"""


# ───────────────────────────── small readers ─────────────────────────────
def _e(x) -> str:
    """The one escape: every builder text enters the HTML through here, once."""
    return html.escape("" if x is None else str(x), quote=True)


def _d(x) -> dict:
    return x if isinstance(x, dict) else {}


def _l(x) -> list:
    return list(x) if isinstance(x, (list, tuple)) else []


def _s(x) -> str:
    """The text when it is a non-blank string, else "" (never a made-up value)."""
    return x if isinstance(x, str) and x.strip() else ""


def _num(x) -> "float | None":
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return float(x) if math.isfinite(x) else None


def _muted(text) -> str:
    return f'<p class="muted">{_e(text)}</p>'


def _src(text) -> str:
    t = _s(text)
    return f'<div class="src">{_e(t)}</div>' if t else ""


def _h3(text) -> str:
    return f"<h3>{_e(text)}</h3>"


def _tone(x) -> str:
    return x if isinstance(x, str) and x in _TONES else "grey"


def _icon(state) -> tuple:
    """``(glyph, css class)`` for a check row: "✓" only for a pass, "✗" only for a hold, else "—"."""
    try:
        return _ICONS.get(state, _NO_ICON)
    except TypeError:                         # an unhashable state is an unknown state
        return _NO_ICON


def _sign_class(key, text, mask) -> str:
    """The green / red class of a P&L line; never under Hide values (a colour would show the sign)."""
    if mask or key not in _SIGN_KEYS or not isinstance(text, str):
        return ""
    t = text.lstrip()
    if t.startswith("+"):
        return "pos"
    if t.startswith(("-", "−")):
        return "neg"
    return ""


def _masked(item, mask, *, any_state=False) -> bool:
    """True when `item` carries money and Hide values is on. A row's state "ok" is what makes its text
    a figure; any other state is a failure note ("couldn't be read"), shown as written. A check row's
    state is a check result (pass, hold, ...), so a flagged check row is masked in every state."""
    return bool(mask) and isinstance(item, dict) and item.get("money") is True \
        and (any_state or item.get("state", "ok") == "ok")


def _mask_span() -> str:
    return f'<span class="muted">{_e(MASK_TEXT)}</span>'


def _link(url, headline) -> str:
    """The headline as a link only for an http(s) URL; anything else is plain escaped text."""
    text = _e(headline)
    u = _s(url)
    if u:
        try:
            p = urlparse(u.strip())
            ok = p.scheme.lower() in ("http", "https") and bool(p.netloc)
        except ValueError:
            ok = False
        if ok:
            return f'<a href="{_e(u.strip())}" target="_blank" rel="noopener noreferrer">{text}</a>'
    return text


def _facts(items) -> str:
    items = [i for i in items if i]
    return '<ul class="facts">' + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else ""


def _card(title, inner) -> str:
    return f'<div class="card"><h4>{_e(title)}</h4>{inner}</div>'


def _block(sec, fallback, build) -> str:
    """One section: its heading and body. An ok section's own title is the heading (else `fallback`);
    any other state, or a missing / non-dict section, is the heading plus one muted line."""
    if isinstance(sec, dict) and sec.get("state") == "ok":
        try:
            body = build(sec)
        except Exception:
            _log.warning("research_report_html: the %r section failed", fallback, exc_info=True)
            return _h3(fallback) + _muted(_UNBUILT)
        why = _s(sec.get("why"))
        return _h3(_s(sec.get("title")) or fallback) + body + (_muted(why) if why else "")
    why = _s(_d(sec).get("why")) if isinstance(sec, dict) else ""
    return _h3(fallback) + _muted(why or _UNBUILT)


# ───────────────────────────── 1-2 header, as-of, decision ─────────────────────────────
def _strip_html(core, evidence) -> str:
    hdr = _d(core.get("header"))
    dec = _d(core.get("decision"))
    ticker = _s(hdr.get("ticker")) or _s(core.get("ticker")) or _s(evidence.get("ticker"))
    parts = [f'<span class="tk">{_e(ticker)}</span>'] if ticker else []
    if hdr.get("state") == "ok":
        price = _num(hdr.get("price"))
        if price is not None:
            parts.append(f"<span>{_e(f'${price:,.2f}')}</span>")
        score = _num(hdr.get("score"))
        if score is not None:          # a plain number: no verdict word, no icon (owner N2)
            parts.append(f'<span class="score" title="Composite score">{_e(f"{score:.1f}/100")}</span>')
    else:
        parts.append(f'<span class="muted small">{_e(_s(hdr.get("why")) or _UNBUILT)}</span>')
    if dec.get("state") == "ok" and _s(dec.get("badge")):
        parts.append(f'<span class="chip t-{_tone(dec.get("tone"))}">{_e(dec.get("badge"))}</span>')
    return f'<div class="strip">{"".join(parts)}</div>'


def _asof_html(evidence) -> str:
    sec = evidence.get("as_of")
    if not isinstance(sec, dict):
        return f'<div class="asof">{_e(_UNBUILT)}</div>'
    if sec.get("state") != "ok":
        return f'<div class="asof">{_e(_s(sec.get("why")) or _UNBUILT)}</div>'
    keys = ("title", "built", "phase", "price", "stale", "tables", "home", "why")
    return f'<div class="asof">{_e(" · ".join(_s(sec.get(k)) for k in keys if _s(sec.get(k))))}</div>'


def _decision_html(core) -> str:
    dec = core.get("decision")
    if not isinstance(dec, dict) or dec.get("state") != "ok":
        why = _s(_d(dec).get("why")) or _UNBUILT
        return f'<div class="banner t-grey"><b>{_e(why)}</b></div>'
    body = _s(dec.get("body"))
    out = (f'<div class="banner t-{_tone(dec.get("tone"))}"><b>{_e(dec.get("title"))}</b>'
           + (f'<div class="body">{_e(body)}</div>' if body else "") + "</div>")
    return out + _src(dec.get("source")) + _src(dec.get("caption")) + _src(dec.get("why"))


# ───────────────────────────── 4 the move in context ─────────────────────────────
def _cell(c) -> str:
    c = _d(c)
    pct = _num(c.get("pct"))
    if pct is None:
        return f'<td class="muted">{_e(c.get("text"))}</td>'
    shown = round(pct, 1)
    cls = "pos" if shown > 0 else "neg" if shown < 0 else ""
    return f'<td class="{cls}">{_e(c.get("text"))}</td>'


def _move_body(sec) -> str:
    cols = [_d(c) for c in _l(sec.get("columns"))]
    n = len(cols)
    out = ["<table><tr><th></th>" + "".join(f"<th>{_e(c.get('label'))}</th>" for c in cols) + "</tr>"]
    for i, r in enumerate(x for x in _l(sec.get("rows")) if isinstance(x, dict)):
        attr = "" if i == 0 else ' class="muted"'
        label = f'<td{attr}>{_e(r.get("label"))}</td>'
        if r.get("state") == "ok":
            cells = [_cell(c) for c in _l(r.get("cells"))]
            cells += ['<td class="muted">—</td>'] * max(0, n - len(cells))
            out.append(f"<tr>{label}{''.join(cells)}</tr>")
        else:
            out.append(f'<tr>{label}<td class="muted" colspan="{max(n, 1)}">'
                       f'{_e(_s(r.get("why")) or "—")}</td></tr>')
    out.append("</table>")
    vol = _s(sec.get("volume"))
    return "".join(out) + (f'<div style="margin-top:6px">{_e(vol)}</div>' if vol else "") \
        + _src(sec.get("footer"))


def _g40_html(row) -> str:
    r = _d(row)
    if not r:
        return ""
    glyph, cls = _icon(r.get("state"))
    s = (f'<span class="{cls}" title="{_e(str(r.get("state")).replace("_", " "))}">{_e(glyph)}</span> '
         f'<b>{_e(r.get("label"))}</b>: {_e(r.get("reading"))}')
    clears = _s(r.get("clears_when"))
    if clears:
        s += f' <span class="muted">Clears when: {_e(clears)}</span>'
    return s


def _stretch_body(sec) -> str:
    items = [_g40_html(sec.get("g40"))]
    for f in _l(sec.get("facts")):
        f = _d(f)
        items.append(f'<span class="muted">{_e(f.get("label"))}:</span> {_e(f.get("text"))}')
    return _facts(items)


def _context_html(evidence) -> str:
    cards = []
    for key, fallback, body in (("move", "Price moves", _move_body),
                                ("stretch", "Price stretch", _stretch_body)):
        sec = evidence.get(key)
        if isinstance(sec, dict) and sec.get("state") == "ok":
            try:
                cards.append(_card(_s(sec.get("title")) or fallback, body(sec)))
                continue
            except Exception:
                _log.warning("research_report_html: the %r section failed", key, exc_info=True)
                why = _UNBUILT
        else:
            why = (_s(_d(sec).get("why")) if isinstance(sec, dict) else "") or _UNBUILT
        cards.append(_card(fallback, _muted(why)))
    return _h3("The move in context") + f'<div class="grid2">{"".join(cards)}</div>'


# ───────────────────────────── 5 your position ─────────────────────────────
def _position_body(sec, mask) -> str:
    out = ["<table>"]
    for r in (x for x in _l(sec.get("rows")) if isinstance(x, dict)):
        label = f'<td class="muted">{_e(r.get("label"))}</td>'
        if _masked(r, mask):
            val = f"<td>{_mask_span()}</td>"
        elif r.get("state") == "ok":
            val = f'<td class="{_sign_class(r.get("key"), r.get("text"), mask)}">{_e(r.get("text"))}</td>'
        else:
            val = f'<td class="muted">{_e(r.get("text"))}</td>'
        out.append(f"<tr>{label}{val}</tr>")
    out.append("</table>")
    return "".join(out) + _src(sec.get("source"))


def _position_html(evidence, mask) -> str:
    pos = evidence.get("position")
    if isinstance(pos, dict) and pos.get("state") == "not_applicable":
        return ""                        # held names only: no block for a name you don't hold
    return _block(pos, "Your position", lambda s: _position_body(s, mask))


# ───────────────────────────── 6 checks ─────────────────────────────
def _checks_body(sec, mask) -> str:
    rows = [r for r in _l(sec.get("rows")) if isinstance(r, dict)]
    if not rows:
        return _muted("—")
    out = ["<table><tr><th>Check</th><th>Result</th><th>Reading</th><th>Clears when</th></tr>"]
    for r in rows:
        glyph, cls = _icon(r.get("state"))
        reading = _mask_span() if _masked(r, mask, any_state=True) else _e(r.get("reading"))
        clears = _s(r.get("clears_when"))
        out.append(
            f'<tr><td>{_e(r.get("label"))}</td>'
            f'<td class="{cls}" title="{_e(str(r.get("state")).replace("_", " "))}">{_e(glyph)}</td>'
            f"<td>{reading}</td>"
            + (f"<td>{_e(clears)}</td>" if clears else '<td class="muted">—</td>') + "</tr>")
    out.append("</table>")
    return "".join(out)


# ───────────────────────────── 7 what would change the call ─────────────────────────────
def _change_body(sec) -> str:
    items = []
    clears = _s(sec.get("clears_when"))
    if clears:
        items.append(f"<b>Clears when:</b> {_e(clears)}")
    items += [_e(x) for x in _l(sec.get("lines")) if _s(x)]
    return _facts(items) + _src(sec.get("source"))


# ───────────────────────────── 8 what the score is made of ─────────────────────────────
def _points_cell(items) -> str:
    return "<br>".join(_e(_d(i).get("text")) for i in _l(items) if _s(_d(i).get("text")))


def _score_body(sec) -> str:
    pillars = [p for p in _l(sec.get("pillars")) if isinstance(p, dict)]
    has_half = any(_l(p.get("neither")) for p in pillars)
    ncols = 5 if has_half else 4
    head = ("<tr><th>Pillar</th><th>Score</th><th>Lifts it</th><th>Weighs on it</th>"
            + ("<th>At exactly half</th>" if has_half else "") + "</tr>")
    out, half_notes = ["<table>" + head], []
    for p in pillars:
        score = _num(p.get("score"))
        if score is not None:
            width = min(100.0, max(0.0, score))
            score_cell = f'{_e(f"{score:.0f}")}<div class="bar"><i style="width:{width:.1f}%"></i></div>'
        else:
            score_cell = '<span class="muted">—</span>'
        lifts, weighs, neither = (_points_cell(p.get(k)) for k in ("lifts", "weighs", "neither"))
        first = f'<td>{_e(p.get("label"))}</td><td>{score_cell}</td>'
        extras = [x for x in _l(p.get("notes")) if _s(x)]
        if p.get("state") == "ok" and (lifts or weighs or neither):
            cells = f"<td>{lifts}</td><td>{weighs}</td>" + (f"<td>{neither}</td>" if has_half else "")
            out.append(f"<tr>{first}{cells}</tr>")
            extras += [x for x in (_s(p.get("text")), _s(p.get("why"))) if x]
        else:
            why, text = _s(p.get("why")), _s(p.get("text"))
            lines = [_s(_d(x).get("text")) for x in _l(p.get("lines"))]
            msgs = [m for m in (why, text if text != why else "", *lines) if m]
            body = "<br>".join(_e(m) for m in msgs) if msgs else "—"
            out.append(f'<tr>{first}<td class="muted" colspan="{ncols - 2}">{body}</td></tr>')
        if extras:
            out.append(f'<tr><td></td><td class="muted small" colspan="{ncols - 1}">'
                       + "<br>".join(_e(x) for x in extras) + "</td></tr>")
        hn = _s(p.get("half_note"))
        if hn and hn not in half_notes:
            half_notes.append(hn)
    out.append("</table>")
    return "".join(out) + "".join(_src(h) for h in half_notes) + _src(sec.get("weights_line"))


# ───────────────────────────── 9 price levels, 10 exit plan and risk ─────────────────────────────
def _levels_body(sec) -> str:
    items = [_e(sec.get(k)) for k in ("above", "below", "highest", "lowest", "range52", "atr")
             if _s(sec.get(k))]
    zone = _d(sec.get("entry_zone"))
    if _s(zone.get("text")):
        items.append(_e(zone.get("text")))
    elif _s(sec.get("entry_zone_why")):
        items.append(_e(sec.get("entry_zone_why")))
    return _facts(items) + "".join(_src(n) for n in _l(sec.get("notes")))


def _rung_li(r, mask) -> str:
    r = _d(r)
    reached = _s(r.get("reached_text"))         # a market-price fact (the highest close): never masked
    if _masked(r, mask):
        return (f'<li>{_mask_span()} <span class="muted">· {_e(r.get("label"))}</span>'
                + (f' <span class="muted">· {_e(reached)}</span>' if reached else "") + "</li>")
    s = _e(r.get("text"))
    return f'<li>{s}' + (f' <span class="muted">· {_e(reached)}</span>' if reached else "") + "</li>"


def _exit_body(sec, mask) -> str:
    rungs = "".join(_rung_li(r, mask) for r in _l(sec.get("rungs")))
    ladder = (f'<ul class="facts">{rungs}</ul>' if rungs else "") \
        + "".join(_src(x) for x in _l(sec.get("lines")))
    other = _facts([_e(sec.get(k)) for k in ("base_target", "earnings", "thesis") if _s(sec.get(k))])
    return f'<div class="grid2"><div class="card">{ladder}</div><div class="card">{other}</div></div>'


def _risk_html(risk, mask) -> str:
    r = _d(risk)
    label = "<b>Dollar loss at the stop:</b>"
    if r.get("state") == "ok":
        if _masked(r, mask):
            return f'<div style="margin-top:8px">{label} {_mask_span()}</div>' + _src(r.get("next"))
        return (f'<div style="margin-top:8px">{_e(r.get("line"))}</div>' + _src(r.get("next"))
                + _src(r.get("why")))
    why = _s(r.get("why")) or _UNBUILT
    return f'<div style="margin-top:8px">{label} <span class="muted">{_e(why)}</span></div>'


def _exit_html(core, evidence, mask) -> str:
    return (_block(evidence.get("exit_plan"), "The exit plan", lambda s: _exit_body(s, mask))
            + _risk_html(core.get("risk"), mask))


# ───────────────────────────── 11 book, 12-14 news / fundamentals / analysts ─────────────────────────────
def _book_body(sec, mask) -> str:
    items = []
    for r in (x for x in _l(sec.get("rows")) if isinstance(x, dict)):
        label = f'<b>{_e(r.get("label"))}:</b>'
        text = _s(r.get("text"))
        if _masked(r, mask):
            items.append(f"{label} {_mask_span()}")
        elif r.get("state") in ("ok", _PASS, _HOLD):
            # the correlated-group row carries the check states: a pass or a hold is a stated call
            items.append(f"{label} {_e(text)}")
        else:
            items.append(f"{label} —" + (f' <span class="muted">{_e(text)}</span>'
                                         if text and text != "—" else ""))
    return _facts(items)


def _news_body(sec) -> str:
    out = []
    for h in (x for x in _l(sec.get("rows")) if isinstance(x, dict)):
        label = h.get("label")
        icon = _NEWS_ICONS.get(label, "•") if isinstance(label, str) else "•"
        tail = " · ".join(_s(h.get(k)) for k in ("publisher", "when") if _s(h.get(k)))
        out.append(f'<div class="hl"><span title="{_e(label)}">{_e(icon)}</span> '
                   f'{_link(h.get("url"), h.get("headline"))}'
                   + (f' <span class="muted small">· {_e(tail)}</span>' if tail else "") + "</div>")
    empty = _s(sec.get("empty"))
    return "".join(out) + (_muted(empty) if empty else "") + _src(sec.get("unrelated"))


def _fund_body(sec) -> str:
    out = ["<table>"]
    for r in (x for x in _l(sec.get("rows")) if isinstance(x, dict)):
        out.append(f'<tr><td class="muted">{_e(r.get("label"))}</td><td>{_e(r.get("text"))}</td></tr>')
    out.append("</table>")
    return "".join(out) + "".join(_src(n) for n in _l(sec.get("notes")))


def _analysts_body(sec) -> str:
    items = [_e(x) for x in _l(sec.get("street")) if _s(x)]
    if _s(sec.get("used_in_scoring")):
        items.append(_e(sec.get("used_in_scoring")))
    items += [_e(x) for x in _l(sec.get("saved")) if _s(x)]
    return _facts(items) + "".join(_src(n) for n in _l(sec.get("notes")))


# ───────────────────────────── 15 history, 16 next step ─────────────────────────────
def _history_body(sec, mask) -> str:
    parts = []
    rows = []
    for r in (x for x in _l(sec.get("rows")) if isinstance(x, dict)):
        label = f'<b>{_e(r.get("label"))}:</b>'
        if _masked(r, mask):
            rows.append(f"{label} {_mask_span()}")
        else:
            cls = _sign_class(r.get("key"), r.get("text"), mask) if r.get("state") == "ok" else "muted"
            rows.append(f'{label} <span class="{cls}">{_e(r.get("text"))}</span>')
    parts.append(_facts(rows))
    eps = []
    for ep in (x for x in _l(sec.get("episodes")) if isinstance(x, dict)):
        line = _mask_span() if _masked(ep, mask) else _e(ep.get("text"))
        journal = "".join(f'<div class="src">{_e(j)}</div>' for j in _l(ep.get("journal")) if _s(j))
        eps.append(line + journal)
    parts.append(_facts(eps))
    last = _d(sec.get("last_exit"))
    if _s(last.get("text")):
        parts.append(f'<div style="margin-top:6px">{_mask_span() if _masked(last, mask) else _e(last.get("text"))}</div>')
    parts.append(_src(sec.get("gap")))
    parts.append("".join(_src(w) for w in _l(sec.get("warnings"))))
    empty = _s(sec.get("empty"))
    parts.append(_muted(empty) if empty else "")
    return "".join(parts)


def _next_html(core) -> str:
    sec = core.get("next_step")
    if isinstance(sec, dict) and sec.get("state") == "ok":
        why = _s(sec.get("why"))
        return (_h3("Next step") + f'<div class="banner t-neu">{_e(sec.get("text"))}</div>'
                + (_muted(why) if why else ""))
    why = (_s(_d(sec).get("why")) if isinstance(sec, dict) else "") or _UNBUILT
    return _h3("Next step") + _muted(why)


# ───────────────────────────── the entry points ─────────────────────────────
def _head_parts(core, evidence) -> list:
    """The sections above the chart. `_content` and `render_body_parts` share this list, and
    `_tail_parts`, so the order is written once."""
    return [_strip_html(core, evidence), _asof_html(evidence), _decision_html(core)]


def _note_lines(notes) -> str:
    return "".join(_muted(n) for n in _l(notes) if _s(n))


def _chart_block(chart_html, chart_why, chart_notes) -> str:
    """The chart section: heading, the chart (verbatim) and its notes; or, when the chart couldn't be
    drawn, the heading and one muted line with why. Neither given: no section."""
    if isinstance(chart_html, str) and chart_html.strip():
        return _h3("Price chart") + f'<div class="chart">{chart_html}</div>' + _note_lines(chart_notes)
    if isinstance(chart_why, str):
        return _h3("Price chart") + _why_line(chart_why) + _note_lines(chart_notes)
    return ""


def _why_line(why) -> str:
    w = _s(why).strip().rstrip(".")
    return _muted(f"The price chart couldn't be drawn: {w}." if w else "The price chart couldn't be drawn.")


def _tail_parts(core, evidence, mask) -> list:
    hist_fallback = f"Your history in {_s(core.get('ticker')) or _s(evidence.get('ticker')) or 'this name'}"
    return [
        _context_html(evidence),
        _position_html(evidence, mask),
        _block(core.get("checks"), "Checks behind the decision", lambda s: _checks_body(s, mask)),
        _block(core.get("change"), "What would change the call", _change_body),
        _block(evidence.get("score_parts"), "What the score is made of", _score_body),
        _block(evidence.get("levels"), "Price levels", _levels_body),
        _exit_html(core, evidence, mask),
        _block(core.get("book"), "Against your book", lambda s: _book_body(s, mask)),
        _block(evidence.get("news"), "News and sentiment", _news_body),
        _block(evidence.get("fundamentals"), "Fundamentals and valuation", _fund_body),
        _block(evidence.get("analysts"), "Analyst view", _analysts_body),
        _block(evidence.get("history"), hist_fallback, lambda s: _history_body(s, mask)),
        _next_html(core),
    ]


def _content(core, evidence, mask, chart_html, chart_why=None, chart_notes=()) -> str:
    core, evidence = _d(core), _d(evidence)
    return ("".join(_head_parts(core, evidence)) + _chart_block(chart_html, chart_why, chart_notes)
            + "".join(_tail_parts(core, evidence, mask)))


def _fallback_fragment() -> str:
    return f'<div class="drp"><p>{_e(_REPORT_UNBUILT)}</p></div>'


def render_body(core, evidence, *, mask, chart_html=None, chart_why=None, chart_notes=()) -> str:
    """The popup fragment: ``<style>`` plus ``<div class="drp">``. ``mask`` True = Hide values is on.
    Either dict may be None or malformed (the sections it owns then say they couldn't be built). Never
    raises."""
    try:
        return (f"<style>{_CSS}</style>"
                + f'<div class="drp">{_content(core, evidence, bool(mask), chart_html, chart_why, chart_notes)}</div>')
    except Exception:
        _log.warning("research_report_html: the report couldn't be rendered", exc_info=True)
        return _fallback_fragment()


def render_body_parts(core, evidence, *, mask, chart_why=None, chart_notes=()) -> tuple:
    """``(head, tail)`` for the popup, where the chart is drawn between the two halves (``st.html`` runs
    no script, so plotly draws through ``st.plotly_chart``). ``head`` is the strip, the as-of line, the
    decision, the "Price chart" heading and, when `chart_why` is given, the couldn't-be-drawn line;
    ``tail`` is the chart's notes and every section after the chart, in ``render_body``'s order. Each
    half is its own ``<style>`` plus ``<div class="drp">``. Never raises: a half that fails is the
    fragment fallback."""
    core, evidence = _d(core), _d(evidence)
    try:
        head = ("".join(_head_parts(core, evidence)) + _h3("Price chart")
                + (_why_line(chart_why) if isinstance(chart_why, str) else ""))
        head_html = f"<style>{_CSS}</style>" + f'<div class="drp">{head}</div>'
    except Exception:
        _log.warning("research_report_html: the report head couldn't be rendered", exc_info=True)
        head_html = _fallback_fragment()
    try:
        tail = _note_lines(chart_notes) + "".join(_tail_parts(core, evidence, bool(mask)))
        tail_html = f"<style>{_CSS}</style>" + f'<div class="drp">{tail}</div>'
    except Exception:
        _log.warning("research_report_html: the report tail couldn't be rendered", exc_info=True)
        tail_html = _fallback_fragment()
    return head_html, tail_html


def render_document(core, evidence, *, chart_html=None, chart_why=None, chart_notes=(), title) -> str:
    """A complete HTML document for the download: never masked (the owner's own file), the same scoped
    stylesheet, a dark page background. Never raises."""
    try:
        content = f'<div class="drp">{_content(core, evidence, False, chart_html, chart_why, chart_notes)}</div>'
    except Exception:
        _log.warning("research_report_html: the document couldn't be rendered", exc_info=True)
        content = _fallback_fragment()
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f"<title>{_e(title)}</title><style>{_CSS}</style></head>"
            '<body style="margin:0;padding:16px;background:#0e1117">'
            f'<div style="max-width:1100px;margin:0 auto">{content}</div></body></html>')

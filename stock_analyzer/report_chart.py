"""The 📄 Full report's price chart (A8 C3; docs/plans/research-report-pack.md section 4, Q6-Q8).

Pure display: plotly + pandas, no fetch, no streamlit, no DB. The caller hands in the fetched daily
frames and the report's own sections, and this module DRAWS them.

One rule for everything on the chart: it draws only prices from the fetched frames and values the
report's own sections already state. It never decides anything itself: no zone, stop or level of its
own. A stop line exists only where the report states a stop, the entry zone only where the report
states one, turning points (support / resistance) only from the lists the report's levels section reads, and a trade
marker only from the journal fills the report's own history is built from.

Dates: every frame is cut at ``as_of`` (the last completed session, P5), so a bar after it never
draws. ``as_of`` and ``today`` come in as arguments (this module reads no clock).

Plumbing constants live here, not in constants.py: none of them is a decision value.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.graph_objects as go

from stock_analyzer import stop_breach_text, ticker_history
from stock_analyzer.util import finite_or_none

_log = logging.getLogger(__name__)

# 1Y shown plus a 200-day average at its first day is about 451 sessions; 730 calendar days leave a buffer.
FETCH_CALENDAR_DAYS = 730
# The window buttons, in sessions.
RANGES = (("1W", 5), ("1M", 21), ("3M", 63), ("6M", 126), ("1Y", 252))
DEFAULT_RANGE = "3M"
MA_SESSIONS = (50, 200)

_PAD = 0.05
_MUTED = "#6b7280"
_NO_CHART = "an error while drawing it"
# The button colours (plain display plumbing). plotly.js paints a hovered or active button a fixed
# near-white (#F4FAFF) that no layout property changes (updatemenus have no activecolor), so the menus use
# DARK text on a light grey: legible both at rest and under the fixed highlight. The greyed "1D (later)"
# keeps a dark button with muted-but-legible text.
_MENU_BG, _MENU_BORDER = "#d1d5db", "#374151"
_MENU_FONT = {"color": "#111827", "size": 12}
_DISABLED_BG, _DISABLED_FG = "#111827", "#9ca3af"


def fetch_start(as_of: date) -> date:
    """First calendar day to download so the 1Y window and the 200-day average both fit."""
    return as_of - timedelta(days=FETCH_CALENDAR_DAYS)


# ───────────────────────────── small readers ─────────────────────────────
def _d(x) -> dict:
    return x if isinstance(x, dict) else {}


def _l(x) -> list:
    return list(x) if isinstance(x, (list, tuple)) else []


def _money(x: float) -> str:
    return f"${x:,.2f}"


def _day_label(d: date) -> str:
    return f"{d:%a %b} {d.day}"


def _as_date(x) -> "date | None":
    if isinstance(x, datetime):
        return x.date()
    return x if isinstance(x, date) else None


def _unavailable(why: str) -> dict:
    return {"state": "unavailable", "why": why, "fig": None, "notes": []}


def _closes(frame, as_of: date) -> "pd.Series | None":
    """The finite daily Close on sessions ON or BEFORE `as_of` (a naive, normalised, sorted, de-duplicated
    date index), or None when the frame can't be read as prices. Rows after `as_of` are dropped."""
    if not isinstance(frame, pd.DataFrame) or "Close" not in frame.columns:
        return None
    try:
        close = frame["Close"]
        if isinstance(close, pd.DataFrame):          # a duplicated column name: the first one
            close = close.iloc[:, 0]
        vals = pd.to_numeric(close, errors="coerce").replace([math.inf, -math.inf], math.nan)
        idx = pd.DatetimeIndex(frame.index)
        if idx.tz is not None:
            idx = idx.tz_localize(None)
        s = pd.Series(vals.to_numpy(dtype=float), index=idx.normalize()).dropna().sort_index()
        s = s[~s.index.duplicated(keep="last")]
        s = s[s.index <= pd.Timestamp(as_of)]
    except Exception:
        _log.warning("report_chart: a price frame couldn't be read", exc_info=True)
        return None
    return s if len(s) else None


def _padded(vals) -> list:
    lo, hi = min(vals), max(vals)
    span = hi - lo
    pad = span * _PAD if span > 0 else (abs(hi) * _PAD if hi else 1.0)
    return [lo - pad, hi + pad]


def _toggle(label: str, idxs: list, on: bool, layout: "dict | None" = None) -> dict:
    """A show / hide button that restyles ONLY its own traces. `args` runs on the first click, `args2`
    on the second, so a group that starts visible starts with the hide. `layout` (a pair of layout
    updates, shown / hidden) makes it an ``update`` that also flips the layout with the traces."""
    show, hide = {"visible": True}, {"visible": False}
    first, second = (hide, show) if on else (show, hide)
    if layout is None:
        return {"label": label, "method": "restyle", "args": [first, list(idxs)], "args2": [second, list(idxs)]}
    lay_show, lay_hide = layout["show"], layout["hide"]
    lfirst, lsecond = (lay_hide, lay_show) if on else (lay_show, lay_hide)
    return {"label": label, "method": "update", "args": [first, lfirst, list(idxs)],
            "args2": [second, lsecond, list(idxs)]}


def _shares_word(x: float) -> str:
    s = f"{x:,.2f}".rstrip("0").rstrip(".")
    return f"{s} {'share' if s == '1' else 'shares'}"


def _fills(trades_df, t: str, price: float, today):
    """``(fills | None)``: the journal fills in `t` as the report's own history builds them, or None when
    the journal couldn't be read. An empty journal is an empty list (checked and clean)."""
    if not isinstance(trades_df, pd.DataFrame):
        return None
    if len(trades_df) == 0:
        return []
    try:
        h = ticker_history.build_ticker_history(trades_df, t, price, None, today)
    except Exception:
        _log.warning("report_chart: the journal history failed", exc_info=True)
        return None
    if not isinstance(h, dict):
        return None
    out = []
    for ep in _l(h.get("episodes")):
        for f in _l(_d(ep).get("fills")):
            if isinstance(f, dict):
                out.append(f)
    return out


# ───────────────────────────── the chart ─────────────────────────────
def build(*, ticker, frame, index_frame, as_of, core, evidence, home_row, trades_df, today,
          show_trades, sr=None) -> dict:
    """``{"state": "ok" | "unavailable", "why", "fig", "notes"}``. Never raises."""
    try:
        return _build(ticker, frame, index_frame, as_of, core, evidence, home_row, trades_df, today,
                      show_trades, sr)
    except Exception:
        _log.warning("report_chart: the chart couldn't be drawn", exc_info=True)
        return _unavailable(_NO_CHART)


def _build(ticker, frame, index_frame, as_of, core, evidence, home_row, trades_df, today,
           show_trades, sr) -> dict:
    t = str(ticker).strip().upper()
    as_of = _as_date(as_of)
    if as_of is None:
        return _unavailable("the clock couldn't be read")
    close = _closes(frame, as_of)
    if close is None or close.index[-1].date() < as_of:
        return _unavailable(f"{t}'s prices couldn't be read")
    core, evidence, home_row = _d(core), _d(evidence), _d(home_row)
    notes: list = []
    traces: list = []
    groups: dict = {"ma": [], "spx": [], "levels": [], "trades": []}

    def add(trace, group=None) -> int:
        traces.append(trace)
        if group:
            groups[group].append(len(traces) - 1)
        return len(traces) - 1

    sessions = close.index
    x_first, x_last = sessions[0], sessions[-1]
    add(go.Scatter(x=sessions, y=close.to_numpy(), mode="lines", name=t,
                   line={"color": "#60a5fa", "width": 2}, hovertemplate="%{y:$,.2f}"))

    # 50- and 200-day simple averages, only where the full window exists
    mas: dict = {}
    for n, color in zip(MA_SESSIONS, ("#fbbf24", "#a78bfa")):
        if len(close) < n:
            notes.append(f"No {n}-day average: {t} has {len(close)} sessions of prices.")
            continue
        ma = close.rolling(n).mean().dropna()
        mas[n] = ma
        add(go.Scatter(x=ma.index, y=ma.to_numpy(), mode="lines", name=f"{n}-day average",
                       line={"color": color, "width": 1.2}, hovertemplate="%{y:$,.2f}"), "ma")

    # the S&P 500 on its own right-hand axis, hidden until toggled on
    spx = _closes(index_frame, as_of)
    if spx is not None and spx.index[-1].date() < as_of:
        spx = None
    if spx is None:
        notes.append("The S&P 500 comparison couldn't be read.")
    else:
        add(go.Scatter(x=spx.index, y=spx.to_numpy(), mode="lines", name="S&P 500", yaxis="y2",
                       visible=False, line={"color": "#9ca3af", "width": 1.2},
                       hovertemplate="%{y:,.0f}"), "spx")

    # prices the y range must always include when drawn
    must_include: list = []

    def level_line(y: float, label: str, color: str, dash: str, on_chart: bool = False) -> None:
        # the label is the trace name and the hover; only the stop (at most one) also prints on the chart
        text = {"mode": "lines+text", "text": ["", label], "textposition": "top left",
                "textfont": {"color": color, "size": 11}} if on_chart else {"mode": "lines"}
        add(go.Scatter(x=[x_first, x_last], y=[y, y], name=label, showlegend=False,
                       line={"color": color, "width": 1.2, "dash": dash},
                       hovertemplate=label + "<extra></extra>", **text), "levels")

    # the stop: only where the report states one
    pos = _d(evidence.get("position"))
    risk = _d(core.get("risk"))
    stop_val = stop_label = None
    if pos.get("state") == "ok":
        s = finite_or_none(home_row.get("Stop"))
        if s is not None and s > 0:
            stop_val = s
            stop_label = f"Your {stop_breach_text.stop_noun(home_row.get('Stop Type'))} {_money(s)}"
    elif risk.get("state") == "ok":
        s = finite_or_none(risk.get("stop"))
        if s is not None:
            stop_val = s
            stop_label = f"The stop the app would use {_money(s)}"
    if stop_val is not None:
        level_line(stop_val, stop_label, "#ef4444", "dash", on_chart=True)
        must_include.append(stop_val)

    # price levels and the entry zone: only from the report's own levels section
    levels = _d(evidence.get("levels"))
    levels_ok = levels.get("state") == "ok"
    shapes, annotations = [], []
    if levels_ok:
        srd = _d(sr)
        for key, label, color in (("supports", "Low turning point", "#22c55e"), ("resistances", "High turning point", "#f59e0b")):
            for v in (finite_or_none(x) for x in _l(srd.get(key))):
                if v is not None:
                    level_line(v, f"{label} {_money(v)}", color, "dot")
        zone = _d(levels.get("entry_zone"))
        lo, hi = finite_or_none(zone.get("lo")), finite_or_none(zone.get("hi"))
        if lo is not None and hi is not None and lo <= hi:
            must_include += [lo, hi]
            shapes.append({"type": "rect", "xref": "paper", "x0": 0, "x1": 1, "yref": "y", "y0": lo, "y1": hi,
                           "fillcolor": "rgba(34,197,94,0.15)", "line": {"width": 0}, "layer": "below"})
            annotations.append({"xref": "paper", "x": 0.005, "yref": "y", "y": hi, "xanchor": "left",
                                "yanchor": "top", "showarrow": False,
                                "text": f"Entry zone {_money(lo)} to {_money(hi)}",
                                "font": {"color": "#22c55e", "size": 11}})
        else:
            why = levels.get("entry_zone_why")
            why = why.strip() if isinstance(why, str) else ""
            if why.startswith("No entry zone: "):
                why = why[len("No entry zone: "):]
            notes.append("No entry zone is shaded: " + (why or "the entry band couldn't be read."))
    else:
        notes.append("No entry zone is shaded: the price levels couldn't be read.")

    # your trades, on the Close line at the last session on or before each fill's day
    fills = _fills(trades_df, t, float(close.iloc[-1]), today)
    if fills is None:
        notes.append("Your trades couldn't be read.")
    elif fills:
        xs, ys, texts, symbols, colors = [], [], [], [], []
        after = False
        for f in fills:
            fd, act = _as_date(f.get("date")), str(f.get("action", "")).upper()
            if fd is None or act not in ("BUY", "SELL"):
                continue
            if fd > as_of:
                after = True
                continue
            p = sessions.searchsorted(pd.Timestamp(fd), side="right") - 1
            if p < 0:                                   # before the frame's first session: outside every range
                continue
            sh, pr = finite_or_none(f.get("shares")), finite_or_none(f.get("price"))
            if sh is None or pr is None:
                continue
            xs.append(sessions[p])
            ys.append(float(close.iloc[p]))
            texts.append(f"{'Bought' if act == 'BUY' else 'Sold'} {_shares_word(sh)} at {_money(pr)} "
                         f"on {_day_label(fd)}")
            symbols.append("triangle-up" if act == "BUY" else "triangle-down")
            colors.append("#22c55e" if act == "BUY" else "#ef4444")
        if xs and not show_trades:
            # only a trade that would draw is hidden; nothing else is said under Hide values
            notes.append("Your trades are hidden while Hide values is on.")
        elif xs:
            add(go.Scatter(x=xs, y=ys, mode="markers", name="Your trades", hovertext=texts, hoverinfo="text",
                           marker={"symbol": symbols, "color": colors, "size": 11,
                                   "line": {"color": "#0e1117", "width": 1}}), "trades")
        if after and show_trades:
            notes.append(f"A trade after {_day_label(as_of)} shows once that session's close is in.")

    # the window buttons: x range plus a y range computed per window
    def window(n: int) -> dict:
        d0, d1 = sessions[max(0, len(sessions) - n)], x_last
        vals = list(close.loc[d0:d1].to_numpy())
        for ma in mas.values():
            vals += list(ma.loc[d0:d1].to_numpy())
        vals += must_include
        out = {"xaxis.range": [d0.date().isoformat(), d1.date().isoformat()], "yaxis.range": _padded(vals)}
        if spx is not None:
            sv = list(spx.loc[d0:d1].to_numpy())
            if sv:
                out["yaxis2.range"] = _padded(sv)
        return out

    range_buttons = [{"label": lab, "method": "relayout", "args": [window(n)]} for lab, n in RANGES]
    default_i = next(i for i, (lab, _n) in enumerate(RANGES) if lab == DEFAULT_RANGE)
    dflt = range_buttons[default_i]["args"][0]

    menus = [
        {"type": "buttons", "direction": "right", "x": 0.0, "xanchor": "left", "y": 1.2, "yanchor": "bottom",
         "showactive": False, "bgcolor": _DISABLED_BG, "bordercolor": _MENU_BORDER,
         "font": {"color": _DISABLED_FG, "size": 12},
         "buttons": [{"label": "1D (later)", "method": "skip", "args": []}]},
        {"type": "buttons", "direction": "right", "x": 0.1, "xanchor": "left", "y": 1.2, "yanchor": "bottom",
         "showactive": True, "active": default_i, "bgcolor": _MENU_BG, "bordercolor": _MENU_BORDER,
         "font": dict(_MENU_FONT), "buttons": range_buttons},
    ]
    toggles = []
    if groups["spx"]:
        # the right-hand axis shows only while the S&P line does
        toggles.append(_toggle("vs S&P 500", groups["spx"], False,
                               {"show": {"yaxis2.visible": True}, "hide": {"yaxis2.visible": False}}))
    if groups["ma"]:
        toggles.append(_toggle("50 / 200-day", groups["ma"], True))
    if groups["levels"]:
        toggles.append(_toggle("Stop + turning points", groups["levels"], True))
    if groups["trades"]:
        toggles.append(_toggle("Your trades", groups["trades"], True))
    if toggles:
        menus.append({"type": "buttons", "direction": "right", "x": 0.0, "xanchor": "left", "y": 1.05,
                      "yanchor": "bottom", "showactive": False, "bgcolor": _MENU_BG,
                      "bordercolor": _MENU_BORDER, "font": dict(_MENU_FONT), "buttons": toggles})

    fig = go.Figure(data=traces)
    fig.update_layout(
        template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        height=420, margin={"l": 55, "r": 55 if spx is not None else 20, "t": 100, "b": 60},
        # the legend is a key only (the 50-day line from the 200-day one): no click hides a line
        showlegend=True, legend={"orientation": "h", "x": 0, "y": -0.12, "xanchor": "left", "yanchor": "top",
                                 "itemclick": False, "itemdoubleclick": False, "font": {"size": 11}},
        hovermode="x unified", updatemenus=menus, shapes=shapes, annotations=annotations,
        xaxis={"range": dflt["xaxis.range"]},
        yaxis={"range": dflt["yaxis.range"], "tickprefix": "$"},
    )
    if spx is not None and "yaxis2.range" in dflt:
        fig.update_layout(yaxis2={"overlaying": "y", "side": "right", "showgrid": False, "visible": False,
                                  "range": dflt["yaxis2.range"]})
    return {"state": "ok", "why": None, "fig": fig, "notes": notes}


def html(fig) -> str:
    """The chart as an HTML fragment with plotly embedded (the download works offline, Q8)."""
    return fig.to_html(full_html=False, include_plotlyjs=True, config={"displaylogo": False})

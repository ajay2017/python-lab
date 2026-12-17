"""Bottom dock: a VS Code-style panel pinned to the bottom of every page (pure, no streamlit).

The dock is on every page (owner 2026-11-19). It is a keyed ``st.container``
(``.st-key-home_dock``) declared at module level in app.py, before page
dispatch, so a page that stops early still gets it; the CSS built here pins it
to the bottom of the screen, so where it is declared does not decide where it
shows. Sticky pinning (which keeps the main column's width) was proven on
Railway in the C0 probe, so the probe's fixed-position fallback and its URL
switch are gone. C1: on 🏠 Home the dock has fixed-label tabs (Notices, Live
Prices, Markets; no counts in a label, because Streamlit fixes the labels when
``st.tabs`` is called, before Home computes anything). C1c retired the Act Today
pointer and its tab (Today's Brief says the same), leaving Notices first. C1b: every
other page has the same three tabs; there the Notices tab is one dated line from
Home's last build (see ``home_dock_digest``) and Live Prices shows the held
positions Home last loaded. Home and the other pages use separate widget keys, and
both get a fresh tab key per full script run. See docs/plans/home-dock.md. ``.st-key-home_dock`` keeps its old name,
because renaming the key would only churn. Display only: no gate, no
threshold, no count logic.
"""
from __future__ import annotations

DOCK_KEY = "home_dock"
# Keys for the dock on every page except Home.
DOCK_EXPANDER_KEY = "_home_dock_exp"
DOCK_TABS_KEY = "_home_dock_tabs"
# Separate keys on Home (its Notices tab is a different pane from the other pages').
HOME_DOCK_EXPANDER_KEY = "_home_dock_exp_home"
HOME_DOCK_TABS_KEY = "_home_dock_tabs_home"

# Tab labels are fixed (no counts): Streamlit sets them, and the starting tab, when
# st.tabs is called at module level, before Home has computed anything. The first
# tab is the default.
HOME_DOCK_TABS = ("⚠️ Notices", "💹 Live Prices", "📈 Markets")
OTHER_DOCK_TABS = HOME_DOCK_TABS   # C1b: the same three tabs on every page
# The title bar exists only to fold the dock (owner Q1). Naming the tabs in it
# repeated the tab row right under it (owner 2026-11-19), so it is one muted word,
# styled slim by _TITLE_BAR_RULE.
DOCK_TITLE = "Dock"

# Owner Q6 (2026-11-19): about 3 rows of content. A display size, not a decision
# threshold, so it lives here and not in constants.py.
DOCK_PANE_HEIGHT_PX = 170

# The dock's flex child of its parent vertical block, whether the keyed container
# is the child itself or is wrapped one level (Streamlit 1.57's stLayoutWrapper).
_DOCK_CHILD = (
    '[data-testid="stVerticalBlock"] > '
    ":is(.st-key-home_dock, :has(> .st-key-home_dock))"
)
# The vertical block that directly holds the dock (the page's main block).
_DOCK_PARENT = (
    '[data-testid="stVerticalBlock"]:has(> '
    ":is(.st-key-home_dock, :has(> .st-key-home_dock)))"
)

# Streamlit 1.57.0 frontend (static/js/index.*.js, utils.*.js): the fixed header
# (stHeader, position: absolute) is theme.sizes.headerHeight = 3.75rem, and
# stMainBlockContainer's default padding-top is 6rem (4.5rem or 8rem in embedded /
# top-nav modes, neither used here). 6rem left ~2.25rem of blank space under the
# header; the content starts at the header's height plus a small gap instead.
# Never 0: content must not slide under the header.
_HEADER_HEIGHT_REM = 3.75
_TOP_PAD_REM = _HEADER_HEIGHT_REM + 0.5

# Streamlit's own theme backgroundColor (.streamlit/config.toml) and a muted border.
_BG = "#131722"
_BORDER = "1px solid #31333f"

# Cap the open dock so it can't eat a phone screen.
_CAP_RULE = (
    ".st-key-home_dock { max-height: 45vh; overflow: auto; }"
)

# A slim, muted title bar. Streamlit 1.57's expander header is a `summary` inside
# `details` inside [data-testid="stExpander"] (static/js/src.*.js); its label is
# rendered as markdown, so the paragraph's font size is set too. Scoped to the
# dock's key class so no other expander changes.
_TITLE_BAR_RULE = (
    '.st-key-home_dock [data-testid="stExpander"] summary '
    "{ padding: 2px 10px; min-height: 0; color: #9ca3af; } "
    '.st-key-home_dock [data-testid="stExpander"] summary p '
    "{ font-size: 0.78rem; margin: 0; } "
)

_STICKY_CSS = (
    "<style>"
    f"{_DOCK_CHILD} {{ order: 9999; position: sticky; bottom: 0; z-index: 990; "
    f"background: {_BG}; border-top: {_BORDER}; padding-top: 4px; margin-top: auto; }} "
    # At the end of the page a sticky element rests at its own place in the flow,
    # so Streamlit's bottom padding (~10rem) showed as a blank band under the dock
    # (C0 probe, owner 2026-11-19). The CSS is emitted on every page now.
    f'[data-testid="stMainBlockContainer"] {{ padding-top: {_TOP_PAD_REM:g}rem; '
    "padding-bottom: 0; } "
    # A page shorter than the screen (📖 User Guide with its sections collapsed)
    # left the dock floating mid-screen: sticky only holds an element at the
    # bottom when the page is taller than the screen (owner 2026-11-19). The
    # vertical block holding the dock is made at least one screen tall (minus
    # the main block's top padding, _TOP_PAD_REM), and the dock's `margin-top: auto`
    # above pushes it to that block's bottom.
    f'{_DOCK_PARENT} {{ min-height: calc(100dvh - {_TOP_PAD_REM:g}rem); }} '
    f"{_CAP_RULE}"
    f"{_TITLE_BAR_RULE}"
    "</style>"
)


def dock_css() -> str:
    """The complete ``<style>`` block for the dock: a constant, no input."""
    return _STICKY_CSS


def dock_tabs(on_home: bool) -> tuple[str, ...]:
    """The tab labels, in order: the same three on every page (C1b)."""
    return HOME_DOCK_TABS if on_home else OTHER_DOCK_TABS


def dock_title(on_home: bool) -> str:
    """The dock's collapsible title bar: the same single word on every page
    (``on_home`` is kept so the call site stays symmetric with the tabs)."""
    return DOCK_TITLE


def home_tabs_key(run_n: int) -> str:
    """Home's ``st.tabs`` key for full script run number ``run_n``.

    Streamlit's frontend keeps the picked tab as element state under the block
    id, which is built from the key alone, and restores it on every run while
    the labels are unchanged. A fixed key would therefore leave Home on a tab
    the owner picked earlier (say Live Prices), hiding the Needs-a-look line.
    A fresh key per FULL script run resets the dock to its first tab (Notices);
    a fragment rerun (the 60 s Live Prices and
    Markets refresh) does not execute module code, so the counter, and with it
    the key, does not change and a tab picked between full runs survives it.
    """
    return f"{HOME_DOCK_TABS_KEY}_{run_n}"


def other_tabs_key(run_n: int) -> str:
    """The ``st.tabs`` key on every page but Home, fresh per full script run for
    the same reason as ``home_tabs_key``."""
    return f"{DOCK_TABS_KEY}_{run_n}"


def dock_tabs_key(on_home: bool, run_n: int = 0) -> str:
    """The ``st.tabs`` widget key: per full script run on every page (see
    ``home_tabs_key``), with separate prefixes for Home and the other pages."""
    return home_tabs_key(run_n) if on_home else other_tabs_key(run_n)


def dock_expander_key(on_home: bool) -> str:
    """The dock expander's widget key (separate on Home)."""
    return HOME_DOCK_EXPANDER_KEY if on_home else DOCK_EXPANDER_KEY


# M2 C3 (XcUnreadReadsClean): the one line every day-move reader shows when Home's price
# cross-check published None (it failed, was paused with names held, or Home hasn't run).
XC_UNREAD_NOTE = ("Day moves not cross-checked this session (price check didn't run "
                  "or Home hasn't run yet).")


def missing_index_note(indices, expected_shorts, trend_lines=None) -> str | None:
    """M2 C1 (IndexTileVanishes): the one muted line naming a Markets tile that is
    not drawn. ``market_indices`` skips an index whose last close can't be read
    (never a made-up 0% move), so without this the tile just vanished.

    ``indices`` is the provider's rows (each has ``short``); None / empty means every
    tile is missing. Names, in ``expected_shorts`` order, each expected short with no
    row; None when nothing is missing. ``trend_lines`` (short -> {"text", "label"})
    comes from the dock's full run, not the index read, so a missing tile's trend text
    is still shown when it exists. Plain text: the caller escapes it. It says nothing
    about buys: the tile's read is separate from Home's build.
    """
    present = {row.get("short") for row in (indices or [])}
    missing = [s for s in expected_shorts if s not in present]
    if not missing:
        return None
    note = (f"{', '.join(missing)} not shown: Yahoo returned no usable last close "
            "this minute (not a 0% day) · retrying every 60s")
    for short in missing:
        line = trend_lines.get(short) if trend_lines else None
        text = line.get("text") if isinstance(line, dict) else None
        if text:
            note += f" · {short} trend: {text}"
    return note

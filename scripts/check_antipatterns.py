#!/usr/bin/env python3
"""Recurring-defect tripwire: fails when a NEW instance of a bug-class that our
audits keep re-finding is introduced into app.py / cron_runner.py /
stock_analyzer/**.py.

Why: the 2026-07-29 and 2026-08-04 full audits showed the findings aren't
random — a handful of *classes* recur because the safe idiom is opt-in and
hand-remembered, and per-feature review is structurally blind to them. This
gate turns "discipline must remember" into "mechanism enforces" for the classes
that are mechanically detectable (see CLAUDE.md "Definition of Done" and the
audit memories project_audit_2026_07_29 / project_audit_2026_08_04).

Rules (each an AST signature, low false-positive by design):
  OFFLINE_SENTINEL_COLLAPSE  — `<any call>(...) or []` / `or {}` / `or ()`,
      OR the semantically identical ternary form `<any call>(...) if <cond>
      else []` / `[] if <cond> else <any call>(...)` (2026-08-24 audit: an
      `IfExp` collapses "couldn't compute" into "checked, empty" exactly like the
      `BoolOp/Or` form — a live instance survived undetected in app.py's F-252
      broker-drift cross-reference until this rule was widened).
      Widened 2026-09-24 (2026-09-24 app review, Q2) from matching ONLY a
      `.get(...)` method call to ANY call — a bare `fetch_x()` or `db.load_y()`
      collapses the same None-on-failure contract the same way when OR'd
      against an empty default; the function's NAME was never the load-bearing
      part of the shape. See `docs/reviews/2026-09-24-app-review.md` Q2 for
      what this widening found in the existing codebase and how each instance
      was resolved (fixed at the source vs. baselined).
      The offline-vs-checked-empty contract (producer returns None on failure)
      is silently defeated at the *consumer* read site by `or []`, turning
      "couldn't compute" into "checked, no risk." The single most-repeated
      finding in the 2026-08-04 audit (hit by 3 of 9 passes). Read with an
      explicit `is None` check (or the shared get_or_offline helper) instead.
      NOTE: deliberately does NOT flag the two-arg default form
      `<something>.get(key, [])` — unlike `or []`, dict.get()'s default only
      fires when the key is genuinely absent, not when it's present and set
      to `None`; since this project's producers set a failed cache key to
      `None` (never omit it), the two-arg form actually preserves the offline
      signal correctly. A 2026-08-05 audit pass proposed widening this rule to
      catch the two-arg form too and was reverted after breaking
      `test_ignores_safe_reads` — that test's `# default arg is fine` comment
      already captured this exact distinction; investigate a prior test
      before broadening a rule's AST match, not just the docstring.
  UNSAFE_HTML_DYNAMIC        — `unsafe_allow_html=True` on a call whose HTML arg
      is dynamic: an f-string / concatenation / bare variable / `.format()`
      or `.join()` call / a call to a locally-defined helper function (the
      last one was a detector blind spot found by the 2026-08-05 audit — a
      helper can build interpolated markup just as easily as an inline
      f-string). This project has paid the XSS class down 7+ times on
      different surfaces. Escape interpolated values (safe_html/html.escape)
      before rendering.
  NAIVE_UTCNOW               — `datetime.utcnow()` (naive AND deprecated); the
      project convention is NY-tz-aware time (pytz / America/New_York).
  NAIVE_DATE_TODAY           — bare `date.today()` / `datetime.today()` / zero-arg
      `datetime.now()`; off-by-one across ~8pm-midnight ET vs the project's
      NY-tz convention (the UTC container has no TZ var). Two-arg `datetime.now(tz)`
      is the correct form and must NOT be flagged. Use the shared trading-day /
      _today_et / _now_et helpers on any time or date that feeds a decision or
      a user-visible timestamp.
  MIXED_TZ_PARSE             — `pd.to_datetime(...)` on `traded_at` WITHOUT
      `format="ISO8601"`. pandas infers a strict format from the first non-null
      value, so a column mixing microsecond and second precision silently
      coerces the non-matching rows to NaT — and `traded_at` genuinely mixes
      (raw-SQL inserts vs Postgres `now()`; see db.recalculate_from_trades).
      `utc=True` alone does NOT fix it. THIRD recurrence of this one class
      (2026-05-28, 2026-08-02, then eight sites at once on 2026-08-23) is what
      earned it a gate. Scoped to `traded_at` only: it is the column with a
      PROVEN mixed writer. `snapshot_date` is a plain `date` (no time to vary)
      and `surfaced_at` is written solely through the SDK — gating on those
      would be an inferred premise. The kwarg VALUE is checked, not merely its
      presence: `format=None` is definitionally the inferred-format behaviour
      this bans, and an explicit strptime format reproduces the original defect
      exactly — both would otherwise read as compliant.
      LIMIT, stated honestly: detection is an AST filter plus a substring scan of
      the call source, so a parse whose column name is ALIASED into a local first
      (`_ta = row.get("traded_at")` then `pd.to_datetime(_ta, ...)`, as in
      risk_advisor) is NOT caught. Those happen to be scalar and so are immune,
      but do not read a green gate as proof that every parse carries the kwarg.
      This rule currently baselines at ZERO, so any hit is a real finding.
      Memory `feedback_pandas_mixed_tz_parsing`.

  PCT_CHANGE_FILL_DEFAULT    — a `.pct_change(...)` call with no `fill_method=`
      keyword. pandas 2.x (production / CI, 2.3.3) defaults to `fill_method="pad"`,
      forward-filling a NaN close into a fake 0.0 return; pandas 3 (the dev
      laptop) defaults to no fill. The implicit default made `beta_vs_market`
      count one more return than `risk_window.book_returns` on prod only
      (register row CiRiskWindowStack). Pass `fill_method=None` explicitly.
      Baselines at ZERO.

  SENTINEL_BARE_TRUTHINESS — `_v = st.session_state.get("<coordination key>")`
      (no default) followed by a bare `if _v:` / `if not _v:` on that name. This is
      the SAME offline-sentinel collapse as the rule above, in the one form that
      rule structurally cannot see: the read itself is clean, and the None is
      destroyed one line later by truthiness. Live instance found 2026-08-26 in the
      app review (D9, app.py Sector Gaps): the producer sets `_div_recs_cache = None`
      when the correlation computation fails, and `if _sg_recs:` folded that into the
      same branch as `[]` = "checked, no gaps", so the section vanished with no
      banner. That was the THIRD consecutive review to find this detector narrower
      than the class it is named for, which is what earns the widening.
      Scoped to the documented coordination keys in _SENTINEL_KEYS rather than every
      session_state read, because only those carry the None-on-failure contract —
      a broad rule would bury the signal. LIMIT, stated honestly: single-assignment
      tracking by name within a file, so a variable reassigned between the read and
      the test, or one passed into a helper and tested there, is NOT caught. Do not
      read a green gate as proof that every consumer honours the sentinel. The
      mapping is write-only (a later `_v = other()` does not clear it), so that
      reassignment case is a FALSE POSITIVE, not a miss. The rule also sees only
      the `if _v:` / `if not _v:` shape — `for x in _v or []`, `len(_v)`,
      subscripting and BoolOp uses are all invisible to it, so a green gate means
      "no new bare-truthiness instance", never "the class is closed."

  MARKDOWN_DOLLAR_PAIR       — (render layer only) a Streamlit markdown-rendered
      call carrying TWO or more unescaped `$` in one string. Shape: a call
      `<x>.markdown|caption|info|warning|error|success|toast(text)` or
      `st.write(text)` (bare `st` only, so `f.write` / `sys.stdout.write` can't
      hit) (first positional arg, else `body=`) OR any
      `<x>.<widget>(..., help=text)`, where
      `_static_dollar_count(text) >= 2`. Streamlit's markdown parser reads two `$`
      on one line as inline LaTeX: both dollar signs vanish and the text between
      them turns into italic math (live incidents 2026-08-27, 2026-09-10,
      2026-09-18; memory `feedback_streamlit_renderer_mismatch`). The project fix
      is a doubled backslash in source (`f"\\${x:,.0f}"`, runtime string has one backslash before the `$`);
      a `$` immediately preceded by a backslash is not counted. `st.metric` is
      NOT a listed attr (it does not render markdown) and is not flagged; a
      receiver whose source text contains "log" (`logger.error`, `_log.info`) is
      exempt on the body check. One hit per call, whether body, `help=` or both
      qualify. A `<s>.replace("$", ...)` call counts zero (it is the runtime
      escape idiom).
      LIMIT, stated honestly: calls with `unsafe_allow_html=True` are skipped
      (raw HTML, a different renderer; see HTML_LITERAL_BOLD). A string built
      across several `+=` pieces that each hold ONE `$` is missed (the Name trace
      takes the MAX of the assignments, not the sum); names are traced one level
      only and only within the enclosing function (module body if top-level); a
      generator-joined row counts as ONE row; widget labels (expander / button
      titles) are not scanned. A green gate means "no new instance of the
      shapes above", not "no LaTeX bug".
  HTML_LITERAL_BOLD          — (render layer only) a call with
      `unsafe_allow_html=True` whose HTML text (first positional arg, else
      `body=`) (a) STARTS with a CommonMark type-6 HTML block tag (`<div`, `<p`,
      `<table`, ... followed by whitespace, `>` or `/>`, case-insensitive; see
      `_HTML_BLOCK_TAGS`) after lstrip(), and (b) contains a literal `**` in a
      string constant reachable through f-string parts, `+`, ternary branches,
      call args, `.format` receivers, join elements or one level of Name tracing
      — EXCEPT constants inside the arguments of `_md_bold` / `md_bold_to_html`,
      which convert the asterisks. WHY the block-tag condition: only an HTML
      block suppresses markdown, so `**bold**` prints its asterisks there (live
      recurrences 2026-08-27 and 2026-10-02). A string that starts with markdown
      text or an INLINE tag (`<span`, `<small`, `<b`, `<abbr`) is still parsed
      as markdown and the bold renders, so those are deliberately NOT flagged.
      The leading fragment is the first string constant in source order (f-string
      first part, `+` left side, each ternary branch, the traced value of a Name).
      Convert with `stock_analyzer.util.md_bold_to_html` (`_md_bold` in app.py).
      LIMIT, stated honestly: `**` arriving through a RUNTIME value (e.g. a
      stock_analyzer function returning "**Do not open ...**" interpolated into
      a div) is invisible to a static scan; only a screenshot, or wrapping the
      value in `_md_bold`, catches that. A blank line (two newlines) inside the
      string resumes markdown, so a `**` after one can be a false positive; a
      string whose leading fragment is an interpolation or an inline tag but
      later opens a block tag is missed.

  DISCLAIMER_TEXT            — a string literal (or an f-string's constant parts), outside
      docstrings, containing a disclaiming phrase from `_DISCLAIMER_PHRASES` (case-insensitive:
      "awareness only", "informational only", "context only", "not a gate", "never changes a
      recommendation", "your call", "worth confirming", "not a reason to ignore", "not a signal
      to act", "not a prediction", "verify against your broker", "verify on your broker", "check
      your broker", "proceed carefully", "consider sizing down", "not a buy signal", "decide for
      yourself", "recommend initiating", "does not recommend buying"; and, in stock_analyzer/ only,
      `_DISCLAIMER_PHRASES_ENGINE`: "before acting", "before relying", "yourself", "check your own"). The app decides, it does not inform (CLAUDE.md "Operating
      posture", owner 2026-12-20): text beside a decision that disclaims it ("awareness only;
      this never changes a recommendation") is a second voice, and was false once a gate
      existed (the leverage stopgap). Batch 1d added this rule; the ~100 sites that existed
      then are baselined and burn down with their batches (docs/reviews/2026-12-20-awareness-only-sweep.md).
      Docstrings (the first statement of a module / class / function) are excluded and comments
      are never seen by the AST. The key is the matched phrase with ~50 characters of the
      literal's own text on each side (not the whole literal, so the baseline stays small and a
      long User Guide paragraph isn't copied into it), each occurrence counted. LIMIT, stated
      honestly: a literal that reaches the screen through a runtime value (a string built from
      pieces, a text read from a file) is not seen, and an LLM prompt string carrying a listed
      phrase is flagged although it is never displayed (baseline it).

Baseline: like check_constants_documented.py, a snapshot of the existing tail is
recorded (scripts/antipattern_baseline.json) so CI is green on day one and only
NEW instances fail. The baseline is keyed on the *normalized source segment*
(not line numbers) so it survives the app.py line-drift that routinely happens
during a refactor. An allowlisted item is a conscious "this instance is
acceptable" checkpoint — burn the baseline down over time, don't grow it.

Usage:
  python scripts/check_antipatterns.py            # check (exit 1 on a new instance)
  python scripts/check_antipatterns.py --init      # (re)write the baseline snapshot
  python scripts/check_antipatterns.py --list       # print every current instance
"""
from __future__ import annotations

import ast
import json
import re
import sys
from collections import Counter
from pathlib import Path

# Copy of the stdlib's private ast._splitlines_no_ff pattern (mimics the
# parser's own line breaks, ignoring form feeds) -- copied rather than calling
# the private function, which a Python upgrade could remove. See
# _Visitor._source_segment.
_LINE_RE = re.compile(r"(.*?(?:\r\n|\n|\r|$))")

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "antipattern_baseline.json"

# The coordination caches that carry the None-on-failure contract (CLAUDE.md
# "Coordination pattern"). Only these are gated by SENTINEL_BARE_TRUTHINESS: a
# key NOT in this set has no documented offline sentinel, so a bare truthiness
# test on it is not a defect. Keep in sync with CLAUDE.md when a producer adds
# a cache. Four documented keys are deliberately OMITTED: _portfolio_value and
# _holdings_sig_at_home_build (scalars, not offline sentinels), the dynamic
# _rh_prices_cache_* family (name is not a literal), and _daily_brief_offline --
# which must NEVER be added, because it is a plain bool whose falsy state is
# meaningful and `if _x:` is the CORRECT idiom for it (app.py:10184, 17361 —
# re-verified 2026-09-01; app.py line numbers drift fast, don't trust these
# without a fresh grep).
_SENTINEL_KEYS = frozenset({
    "_last_port_df", "_port_df_enriched", "_last_held_data", "_last_held_tickers",
    "_port_risk_cache", "_fragility_cache", "_highbeta_share",
    "_risk_high_alerts_cache", "_risk_advisor_recs_cache", "_concentration_recs_cache",
    "_alert_list_cache",
    "_actions_cache", "_div_recs_cache", "_corr_df_cache", "_div_score_cache",
    "_avg_corr_cache", "_risk_pairs_cache", "_div_label_cache",
    "_corr_coverage_cache", "_corr_unchecked_cache", "_grow_today_sectors_cache", "_grow_composites",
    "_grow_composites_coverage", "_acct_gate_cache", "_leverage_cache",
    "_reduce_calls", "_day_shock_cache", "_structural_alert_cache", "_dpnl_cache",
    "_leading_sectors_cache", "_leading_funds_unread_cache", "_market_tone_cache", "_mirror_orphans",
    "_mirror_overexp", "_mirror_overhangs", "_pi_factor_tilt_cache",
    "_broker_drift_cache", "_journal_match_cache", "_home_synth_cache", "_new_position_budget_cache",
    "_wl_held_cache", "_news_feed_cache", "_brief_news_flags_cache", "_home_dock_digest",
    "_n_danger_cache", "_n_warning_cache", "_earnings_posture_alerts_cache",
    "_judgment_opinions_today", "_judgment_capture_failed",
    "_group_cap_cache", "_corr_add_blocks_cache", "_wl_lane_inputs_cache",
})

# The RENDER LAYER: the two entrypoints, which together are ~40k lines that no
# test imports (verified 2026-08-28: zero tests import app.py). A policy
# threshold compared HERE is a decision made in the only part of the codebase
# with no unit coverage — which is why rendering/decision-adjacent defects are
# the ones that reach production, while the pure-logic package catches its own.
# Comparing a threshold inside stock_analyzer/ is correct and NOT flagged; that
# is where decisions belong and where they are tested.
_RENDER_LAYER = {"app.py", "cron_runner.py"}

# DISCLAIMER_TEXT: the phrases that mark text which disclaims a decision instead of stating one.
# Matched case-insensitively against a literal's whitespace-normalised text.
_DISCLAIMER_PHRASES = (
    "awareness only", "informational only", "context only", "not a gate",
    "never changes a recommendation", "your call",
    # SummaryTrackRecordHedge (2026-12-24): the hedge beside 🧾 Summary's
    # sell rows ("worth confirming before you act, not a reason to ignore the
    # call") and the Avg Score tooltip ("not a signal to act").
    "worth confirming", "not a reason to ignore", "not a signal to act",
    "not a prediction",
    # VerifyWithBrokerLines (2026-12-25): the hand-off to the owner's broker that stands in for
    # a decision ("verify against your broker before acting"). State what is in force instead.
    "verify against your broker", "verify on your broker", "check your broker",
    # HealthOtherDimensionCopy (2026-12-25): "review the exit advisor for trim candidates" sent the
    # owner to a screen instead of stating the app's call. State the decision instead.
    "the exit advisor for",
    # Batch 1b C3c (2026-12-26): the 🔍 Market Scanner's Top Picks hedges ("Proceed carefully",
    # "consider sizing down"); the app's call stands in their place.
    "proceed carefully", "consider sizing down",
    # Batch 1b C3d (2026-12-26): 🔔 Catalyst Watch's hedges ("not a buy signal", "Decide for
    # yourself", "does not recommend initiating / buying into earnings"); the app's call on each
    # name stands in their place. ("pure awareness" is NOT listed: it also sits at other sites.)
    "not a buy signal", "decide for yourself", "recommend initiating", "does not recommend buying",
)
# B-W1 (2026-12-31, DeRiskUnreadYourself / CheckBeforeActingEngineLines; spec c:/tmp/lane_c/sell/
# spec.md 2.13 / 2.15): the hand-back phrases that stand in for a decision ("check X before acting",
# "review it yourself"). Checked ONLY in stock_analyzer/ (the engine wording and the email renders in
# notify.py), not in app.py or cron_runner.py: a hit there is the User Guide or another lane's batch.
_DISCLAIMER_PHRASES_ENGINE = ("before acting", "before relying", "yourself", "check your own")
_DISCLAIMER_ENGINE_SCOPE = "stock_analyzer/"
_DISCLAIMER_WINDOW = 50   # characters of the literal kept on each side of a match, for the key

# Files in scope: the two runtimes + the pure-logic package. Tests and scripts
# are intentionally out of scope (a test may deliberately construct a bad case).
TARGETS = [ROOT / "app.py", ROOT / "cron_runner.py"] + sorted(
    (ROOT / "stock_analyzer").rglob("*.py")
)


def _is_empty_container(node: ast.AST) -> bool:
    if isinstance(node, (ast.List, ast.Set, ast.Tuple)):
        return len(node.elts) == 0
    if isinstance(node, ast.Dict):
        return len(node.keys) == 0
    return False


def _has_get_call(node: ast.AST) -> bool:
    """True if the expr is (or contains at its top level) a `.get(...)` call.

    Deliberately kept `.get()`-only for the IfExp/ternary shape (see
    `visit_IfExp`) even after 2026-09-24's widening of the BoolOp/`or` form
    to `_has_any_call` below. Tried widening this one too (2026-09-24, app
    review Q2) and reverted after a real run: the ternary's condition is
    frequently an INPUT precondition unrelated to the call's own success —
    e.g. `_build_open_lots(t, _hd_trades, _today_et()) if _hd_trades is not
    None else []` guards against a None INPUT, it does not collapse a None
    RETURN VALUE the way `X.get(...) or []` structurally does (`or` only
    falls through when the LEFT side is itself falsy — the call's own
    result, not some unrelated condition). Widening the ternary form to any
    call produced ~30 hits on a single run, the large majority of them
    exactly this false-positive shape. `or`'s semantics don't have that
    ambiguity, so only that form was safe to widen.
    """
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr == "get"
    return False


def _has_any_call(node: ast.AST) -> bool:
    """True if the expr is (or contains at its top level) ANY call.

    Widened 2026-09-24 (2026-09-24 app review, Q2) from `_has_get_call`
    (`.get(...)` only) — used ONLY for the BoolOp/`or` shape (`visit_BoolOp`),
    NOT the ternary shape (see `_has_get_call`'s own docstring for why the
    ternary form stayed narrow). `or`'s semantics make this widening safe:
    `X(...) or []` only falls through to `[]` when `X(...)` itself is
    falsy — a `.get()` call and a bare `fetch_x()`/`db.load_y()` call
    collapse the SAME None-on-failure sentinel the SAME way here; the
    function's NAME was never the load-bearing part of the shape. Confirmed
    live instances the narrower version missed:
    `fetch_earnings_calendar(...) or []` (app.py) and
    `db.load_alert_state(...) or {}` (cron_runner.py, 5 sites) — neither is
    a `.get()` call, both collapse a documented None-on-failure contract.
    See `docs/reviews/2026-09-24-app-review.md` Q2 for what this widening
    found and how each instance was resolved.
    """
    return isinstance(node, ast.Call)


def _sentinel_read_key(node: ast.AST) -> str | None:
    """Key name for `st.session_state.get("<key>")` with NO default argument.

    A supplied default is deliberately NOT matched here: that form is already
    the OFFLINE_SENTINEL_COLLAPSE rule's business when the default is an empty
    container, and a non-empty default is a considered choice.
    """
    if not isinstance(node, ast.Call) or len(node.args) != 1 or node.keywords:
        return None
    if not (isinstance(node.func, ast.Attribute) and node.func.attr == "get"):
        return None
    base = node.func.value
    if not (isinstance(base, ast.Attribute) and base.attr == "session_state"):
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and arg.value in _SENTINEL_KEYS:
        return str(arg.value)
    return None


def _is_dynamic_html(node: ast.AST, escapers: frozenset = frozenset()) -> bool:
    """True if an HTML value is anything other than a plain string literal.

    `escapers` are the local names bound to util's escaping helpers (see
    `escaping_names`). An f-string whose EVERY interpolation is a direct call to
    one of them carries no unescaped attacker-controlled value, so it is not
    dynamic in the sense this rule cares about.

    WHY THIS EXEMPTION EXISTS (2026-08-28). Without it the rule could never burn
    down: wrapping a value in `safe_html()` earned zero credit — the site stayed
    flagged and merely RE-KEYED the baseline on the new source text, which
    happened twice in one day. So the gate charged you for improving escaping
    and paid nothing back, which is the wrong gradient for a ratchet whose whole
    job is to make the safe move the cheap one.

    DELIBERATELY CONSERVATIVE, because this GRANTS an exemption rather than
    withholding one. Only the OUTERMOST expression of each interpolation is
    inspected and it must be a direct `Call` to a collected name:
      * `f"{safe_html(a)} {b}"` — PARTIALLY wrapped, stays flagged. 4 such sites
        exist; every one must keep firing.
      * `f"{outer(safe_html(a))}"` — outer is not an escaper, stays flagged.
      * `f"{safe_html(a) + b}"` — a BinOp, not a Call, stays flagged.
      * a locally-defined `def safe_html` earns nothing, since `escapers` is
        resolved from the import.
    A CONVERSION (`!r`, `!s`, `!a`) cannot reintroduce markup — none of them can
    produce `<` from an already-escaped string — so it does not revoke the
    exemption. A FORMAT_SPEC mostly cannot either, but the earlier claim that it
    "pads, rounds and quotes" was wrong in one case (2026-08-28 review): the fill
    character is arbitrary, so `:<<40` pads with `<`, and in a NESTED spec
    (`f"{safe_html(x):{spec}}"`) that fill is runtime-controlled. Zero such sites
    exist, but a nested spec is now treated as dynamic rather than argued about.

    ONE KNOWN FALSE POSITIVE, accepted on purpose: `app.py` ~33220 interpolates
    `_html.escape(str(_thesis))`, which IS properly escaped but reaches us as an
    ATTRIBUTE call, so it earns nothing and stays flagged. (Five attribute-form
    `_html.escape` sites exist in flagged f-strings — 1218, 6976, 24399, 33217,
    34586 — but four are PARTIAL and would stay flagged even if the attribute
    form were credited, so 33220 is the only true false positive of the five.
    Noted so nobody reopens this on a count of 5.) Crediting it would
    mean matching `.attr == "escape"` on an arbitrary object, or resolving
    `import html as _html` as well — more exemption surface on a security gate
    to clear one site. A false positive here costs a baseline entry; a false
    negative costs an XSS hole. Left flagged deliberately, recorded so it reads
    as a decision rather than an oversight.

    Measured against THIS rule, not the broader one first sketched: as of the
    figures below, of 296 baselined instances, 4 are all-wrapped and 6 are
    f-strings with NO interpolation at all (a plain literal the rule was simply
    wrong about); 214 unwrapped and 4 partial ones keep firing. The first draft
    of this note said 5 / 209 / 8, taken under a definition that also credited
    the attribute form `_html.escape(...)` — which the shipped `ast.Name`-only
    rule does not. Corrected because the figures reconcile exactly
    (209+4+1=214, 4+4=8, 4+1=5), so a future reviewer re-deriving them would
    find 4 partial against a documented 8 and reasonably suspect four sites had
    been silently exempted.

    **Stale as of 2026-09-01 (audit finding): the TOTAL has since drifted from
    296 to 293** (more sites picked up `safe_html`/`md_bold_to_html` wrapping,
    each one earning the 2026-08-28 exemption above and dropping out of the
    baseline) — the four-way breakdown was NOT re-derived, since that requires
    re-classifying all 293 flagged sites by hand, not just re-running the
    count. Don't trust the 296/4/6/214/4 figures without re-deriving them
    first; app.py's high edit velocity means this note will drift again.
    """
    if isinstance(node, ast.JoinedStr):  # f-string
        formatted = [v for v in node.values if isinstance(v, ast.FormattedValue)]
        if not formatted:
            # No interpolation whatsoever — an f-string used for its quoting
            # style alone. Indistinguishable from a Constant at runtime.
            return False
        return not all(
            isinstance(v.value, ast.Call)
            and isinstance(v.value.func, ast.Name)
            and v.value.func.id in escapers
            # A nested format spec smuggles a second, uninspected interpolation
            # in through the fill character. Cheap to refuse; zero live cost.
            and not (
                isinstance(v.format_spec, ast.JoinedStr)
                and any(isinstance(p, ast.FormattedValue) for p in v.format_spec.values)
            )
            for v in formatted
        )
    if isinstance(node, ast.BinOp):  # concatenation ("..." + x, "..." % x)
        return True
    if isinstance(node, ast.Name):  # a variable holding assembled markup
        return True
    if isinstance(node, ast.Call):
        # .format(...) is dynamic; plain "".join([...]) of literals is rare and
        # baselined if benign.
        if isinstance(node.func, ast.Attribute) and node.func.attr in {
            "format",
            "join",
        }:
            return True
        # A call to a locally-defined helper (e.g. `_row(t)`) that builds and
        # returns markup internally is just as dynamic as an inline f-string —
        # the interpolation happens one frame away, not absent (2026-08-05
        # audit: app.py's _tr_evidence_row() went uncaught this way).
        if isinstance(node.func, ast.Name):
            return True
    return False


_MD_CALL_ATTRS = frozenset({
    "markdown", "caption", "info", "warning", "error", "success", "write", "toast",
})
_BOLD_CONVERTERS = frozenset({"_md_bold", "md_bold_to_html"})
# CommonMark type-6 HTML block start-condition tag names.
_HTML_BLOCK_TAGS = frozenset(
    "address article aside base basefont blockquote body caption center col "
    "colgroup dd details dialog dir div dl dt fieldset figcaption figure footer "
    "form frame frameset h1 h2 h3 h4 h5 h6 head header hr html iframe legend li "
    "link main menu menuitem nav noframes ol optgroup option p param search "
    "section summary table tbody td tfoot th thead title tr track ul".split())
_BLOCK_TAG_RE = re.compile(r"<([A-Za-z][A-Za-z0-9]*)(?=[\s>]|/>|$)")


def _starts_with_block_tag(text: str) -> bool:
    m = _BLOCK_TAG_RE.match(text.lstrip())
    return bool(m) and m.group(1).lower() in _HTML_BLOCK_TAGS


def _leading_fragments(node: ast.AST, lookup=None) -> list:
    """Candidate leading static strings of an expression (first str constant in
    source order). A ternary yields both branches; a Name its traced values."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.JoinedStr):
        return _leading_fragments(node.values[0]) if node.values else []
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return _leading_fragments(node.left, lookup)
    if isinstance(node, ast.IfExp):
        return _leading_fragments(node.body, lookup) + _leading_fragments(node.orelse, lookup)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"):
        return _leading_fragments(node.func.value, lookup)
    if isinstance(node, ast.Name) and lookup is not None:
        return [f for v in lookup(node.id) for f in _leading_fragments(v)]
    return []
_UNESCAPED_DOLLAR = re.compile(r"(?<!\\)\$")


def _scope_assignments(scope: ast.AST) -> dict:
    """{name: [value nodes]} for single-Name `Assign` and `AugAssign` targets in
    ONE scope, not descending into nested functions / lambdas / classes. Built
    lazily per scope by the visitor (app.py's module body is ~one big script)."""
    out: dict = {}
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(n, ast.Assign):
            if len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                out.setdefault(n.targets[0].id, []).append(n.value)
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
            out.setdefault(n.target.id, []).append(n.value)
        stack.extend(ast.iter_child_nodes(n))
    return out


def _static_dollar_count(node: ast.AST, lookup=None) -> int:
    """Statically visible `$` not immediately preceded by a backslash.

    `lookup(name) -> [value nodes]` enables the depth-1 Name trace (the max over
    the name's assignments, each counted WITHOUT a lookup so it never recurses).
    Only the branch that renders is counted for a ternary (max), and only the
    format string for `%` (left). See the MARKDOWN_DOLLAR_PAIR docstring."""
    if isinstance(node, ast.Constant):
        return len(_UNESCAPED_DOLLAR.findall(node.value)) if isinstance(node.value, str) else 0
    if isinstance(node, ast.JoinedStr):
        return sum(_static_dollar_count(v, lookup) for v in node.values)
    if isinstance(node, ast.FormattedValue):
        return _static_dollar_count(node.value, lookup)
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Add):
            return _static_dollar_count(node.left, lookup) + _static_dollar_count(node.right, lookup)
        if isinstance(node.op, ast.Mod):
            return _static_dollar_count(node.left, lookup)
        return 0
    if isinstance(node, ast.IfExp):
        return max(_static_dollar_count(node.body, lookup), _static_dollar_count(node.orelse, lookup))
    if isinstance(node, ast.Call):
        f = node.func
        # `<s>.replace("$", chr(92) + "$")` IS the runtime escape idiom, so it
        # counts zero rather than the two literals in its own arguments.
        if (isinstance(f, ast.Attribute) and f.attr == "replace" and node.args
                and isinstance(node.args[0], ast.Constant) and node.args[0].value == "$"):
            return 0
        if (isinstance(f, ast.Attribute) and f.attr == "join" and len(node.args) == 1
                and isinstance(node.args[0], (ast.ListComp, ast.GeneratorExp))):
            return _static_dollar_count(node.args[0].elt, lookup)
        n = sum(_static_dollar_count(a, lookup) for a in node.args)
        if isinstance(f, ast.Attribute) and f.attr == "format":
            n += _static_dollar_count(f.value, lookup)
        return n
    if isinstance(node, ast.Name) and lookup is not None:
        return max((_static_dollar_count(v) for v in lookup(node.id)), default=0)
    return 0


def _has_literal_bold(node: ast.AST, lookup=None) -> bool:
    """True if a string constant reachable from `node` contains `**`, skipping
    anything inside the arguments of an `_md_bold` / `md_bold_to_html` call."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and "**" in node.value
    if isinstance(node, ast.JoinedStr):
        return any(_has_literal_bold(v, lookup) for v in node.values)
    if isinstance(node, ast.FormattedValue):
        return _has_literal_bold(node.value, lookup)
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Add):
            return _has_literal_bold(node.left, lookup) or _has_literal_bold(node.right, lookup)
        if isinstance(node.op, ast.Mod):
            return _has_literal_bold(node.left, lookup)
        return False
    if isinstance(node, ast.IfExp):
        return _has_literal_bold(node.body, lookup) or _has_literal_bold(node.orelse, lookup)
    if isinstance(node, ast.Call):
        f = node.func
        if (getattr(f, "id", None) in _BOLD_CONVERTERS
                or (isinstance(f, ast.Attribute) and f.attr in _BOLD_CONVERTERS)):
            return False
        if (isinstance(f, ast.Attribute) and f.attr == "join" and len(node.args) == 1
                and isinstance(node.args[0], (ast.ListComp, ast.GeneratorExp))):
            return _has_literal_bold(node.args[0].elt, lookup)
        if any(_has_literal_bold(a, lookup) for a in node.args):
            return True
        return isinstance(f, ast.Attribute) and f.attr == "format" and _has_literal_bold(f.value, lookup)
    if isinstance(node, ast.Name) and lookup is not None:
        return any(_has_literal_bold(v) for v in lookup(node.id))
    return False


class _Visitor(ast.NodeVisitor):
    def __init__(self, src: str, rel: str = "", policy_consts: frozenset = frozenset(),
                 escapers: frozenset = frozenset()) -> None:
        self.src = src
        self._lines: list[str] | None = None  # _source_segment's one-time split
        self.rel = rel
        # Local names bound to util's escaping helpers. Same up-front collection
        # as policy_consts and for the same reason: the rule must not depend on
        # imports being visited before the calls that use them. Defaults to
        # EMPTY, so a caller that forgets to pass it grants no exemptions —
        # failing toward flagging, never toward silence.
        self.escapers = escapers
        # Names imported from stock_analyzer.constants INTO this file. Collected
        # up-front by scan() rather than during traversal, so the rule cannot
        # depend on import statements happening to be visited before the
        # comparisons that use them.
        self.policy_consts = policy_consts
        self.hits: list[tuple[str, str]] = []  # (rule, normalized_segment)
        # varname -> sentinel key it was read from, for SENTINEL_BARE_TRUTHINESS.
        self._sentinel_vars: dict[str, str] = {}
        # Keys whose three-state check is in scope on the current branch, so a
        # downstream bare test is already guarded and must NOT be flagged.
        self._guarded_keys: set[str] = set()
        # id() of `datetime.now()` Call nodes that are the receiver of an
        # `.astimezone()` call. Those ARE tz-aware, so flagging them is a false
        # positive — see the NAIVE_DATE_TODAY branch in visit_Call.
        self._tz_safe_calls: set[int] = set()
        # Enclosing-scope stack (Module / FunctionDef) and its lazily built
        # assignment index, for the depth-1 Name trace in the two render rules.
        self._scopes: list[ast.AST] = []
        self._scope_idx: dict[int, dict] = {}
        # id() of the docstring Constant nodes (DISCLAIMER_TEXT skips them); filled by visit_Module.
        self._docstrings: set[int] = set()

    def _lookup(self, name: str) -> list:
        if not self._scopes:
            return []
        scope = self._scopes[-1]
        idx = self._scope_idx.get(id(scope))
        if idx is None:
            idx = self._scope_idx[id(scope)] = _scope_assignments(scope)
        return idx.get(name, [])

    def visit_Module(self, node: ast.Module) -> None:
        # DISCLAIMER_TEXT excludes docstrings: the first statement of the module and of every
        # class / function (found once, up front, so the check needs no traversal order).
        for scope in ast.walk(node):
            if isinstance(scope, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                first = scope.body[0] if scope.body else None
                if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    self._docstrings.add(id(first.value))
        self._scopes.append(node)
        self.generic_visit(node)
        self._scopes.pop()

    def _disclaimer_hits(self, text: str) -> None:
        """DISCLAIMER_TEXT: one hit per occurrence of a listed phrase in `text`."""
        norm = " ".join(text.split())
        low = norm.lower()
        phrases = _DISCLAIMER_PHRASES
        if self.rel.startswith(_DISCLAIMER_ENGINE_SCOPE):
            phrases = phrases + _DISCLAIMER_PHRASES_ENGINE
        for phrase in phrases:
            start = 0
            while True:
                i = low.find(phrase, start)
                if i < 0:
                    break
                a = max(0, i - _DISCLAIMER_WINDOW)
                b = min(len(norm), i + len(phrase) + _DISCLAIMER_WINDOW)
                self.hits.append(("DISCLAIMER_TEXT", f"{phrase} | {norm[a:b]}"))
                start = i + len(phrase)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and id(node) not in self._docstrings:
            self._disclaimer_hits(node.value)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        # The constant parts joined, each interpolation a "{}" placeholder, so a phrase that
        # an interpolation splits is not matched and one that doesn't is matched once.
        text = "".join(p.value if isinstance(p, ast.Constant) and isinstance(p.value, str) else "{}"
                       for p in node.values)
        self._disclaimer_hits(text)
        for p in node.values:                       # an interpolation may hold its own literals
            if isinstance(p, ast.FormattedValue):
                self.visit(p)

    def visit_FunctionDef(self, node: "ast.FunctionDef | ast.AsyncFunctionDef") -> None:
        self._scopes.append(node)
        self.generic_visit(node)
        self._scopes.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def _seg(self, node: ast.AST) -> str:
        seg = self._source_segment(node) or ""
        return " ".join(seg.split())  # normalize whitespace/newlines

    def _source_segment(self, node: ast.AST) -> str | None:
        """ast.get_source_segment(self.src, node) (padded=False), but splitting
        the source into lines ONCE per file. The stdlib re-splits the whole
        file on every call; with ~800 calls against app.py's 44k lines that was
        ~half the scan's runtime (2026-10-13 profile: 30s of 65s), pushing this
        gate toward its 60s timeout -- where it fails OPEN. Same line splitter
        (_LINE_RE) and the same byte-offset slicing, so segments -- the
        baseline keys -- are byte-identical; tests/test_check_antipatterns.py
        pins that against the stdlib."""
        start = getattr(node, "lineno", None)
        end = getattr(node, "end_lineno", None)
        col_offset = getattr(node, "col_offset", None)
        end_col_offset = getattr(node, "end_col_offset", None)
        if start is None or end is None or col_offset is None or end_col_offset is None:
            return None
        lineno, end_lineno = start - 1, end - 1
        if self._lines is None:
            self._lines = [m[0] for m in _LINE_RE.finditer(self.src)]
        lines = self._lines
        if end_lineno == lineno:
            return lines[lineno].encode()[col_offset:end_col_offset].decode()
        first = lines[lineno].encode()[col_offset:].decode()
        last = lines[end_lineno].encode()[:end_col_offset].decode()
        return first + "".join(lines[lineno + 1:end_lineno]) + last

    def visit_Assign(self, node: ast.Assign) -> None:
        # SENTINEL_BARE_TRUTHINESS, part 1: remember `_v = ss.get("<key>")`.
        key = _sentinel_read_key(node.value)
        if key and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            self._sentinel_vars[node.targets[0].id] = key
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        # An `if _coord_cache_state("<key>") != "ready":` branch handles the
        # missing/offline states explicitly, so any bare test on that key in the
        # SAME if/elif chain is downstream of a real guard. Recognising this here
        # rather than baselining the instance matters: a baseline entry is keyed
        # on the source segment, so deleting the guard would leave the segment
        # unchanged and the gate silently green. This way the guard is what
        # clears the hit, and removing it brings the hit back.
        guarded_here: set[str] = set()
        for sub in ast.walk(node.test):
            if (isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Name)
                    and sub.func.id == "_coord_cache_state"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)):
                guarded_here.add(str(sub.args[0].value))
        self._guarded_keys |= guarded_here

        # SENTINEL_BARE_TRUTHINESS, part 2: `if _v:` / `if not _v:` on one.
        test = node.test
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            test = test.operand
        if isinstance(test, ast.Name) and test.id in self._sentinel_vars:
            if self._sentinel_vars[test.id] not in self._guarded_keys:
                self.hits.append((
                    "SENTINEL_BARE_TRUTHINESS",
                    "%s <- session_state.get(%r)" % (test.id, self._sentinel_vars[test.id]),
                ))
        self.generic_visit(node)
        self._guarded_keys -= guarded_here

    def visit_Compare(self, node: ast.Compare) -> None:
        """POLICY_DECISION_IN_RENDER — a threshold comparison in the untested
        entrypoints.

        Not a bug per se: every one of the baselined instances (93 total / 88
        distinct segments as of 2026-09-01 — re-verify before quoting, this
        count net-decreases as extractions land, e.g. this same audit pass
        pulled the Home risk-banner RAG comparison out into
        `home_risk_synthesis.classify_risk_banner`) may be perfectly correct
        today. It is a RATCHET. Each such comparison is an investment-policy
        decision (a breach, a tone classification, a staleness call) evaluated
        where nothing can unit-test it, so the only verification it ever gets
        is a screenshot. Baselined at the current count so nothing must be
        fixed now; a NEW one fails, which makes "extract the decision into a
        pure function in stock_analyzer/ and test it there" the path of least
        resistance rather than a good intention.
        """
        if self.rel in _RENDER_LAYER and self.policy_consts:
            names = {x.id for x in ast.walk(node) if isinstance(x, ast.Name)}
            if names & self.policy_consts:
                self.hits.append(("POLICY_DECISION_IN_RENDER", self._seg(node)))
        self.generic_visit(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        # ANY call (`_has_any_call`, widened 2026-09-24) — safe here because
        # `or` only falls through to the empty default when the call's OWN
        # result is falsy. See `_has_any_call`'s docstring.
        if isinstance(node.op, ast.Or):
            has_get = any(_has_any_call(v) for v in node.values)
            empty_default = any(_is_empty_container(v) for v in node.values[1:])
            if has_get and empty_default:
                self.hits.append(("OFFLINE_SENTINEL_COLLAPSE", self._seg(node)))
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        # `X.get(...) if <cond> else []` / `[] if <cond> else X.get(...)` —
        # the ternary form of the same OFFLINE_SENTINEL_COLLAPSE the `or []`
        # BoolOp form above catches. Checked in both orderings since either
        # side of the ternary may be the `.get()` call (2026-08-24 audit).
        # Deliberately still `.get()`-only (`_has_get_call`, NOT the widened
        # `_has_any_call`) — see `_has_get_call`'s own docstring: unlike `or`,
        # a ternary's condition is frequently an input precondition unrelated
        # to the call's own success, so widening this shape to any call
        # produced mostly false positives on a real run (2026-09-24).
        for get_side, empty_side in ((node.body, node.orelse), (node.orelse, node.body)):
            if _has_get_call(get_side) and _is_empty_container(empty_side):
                self.hits.append(("OFFLINE_SENTINEL_COLLAPSE", self._seg(node)))
                break
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        # UNSAFE_HTML_DYNAMIC
        for kw in node.keywords:
            if (
                kw.arg == "unsafe_allow_html"
                and isinstance(kw.value, ast.Constant)
                and kw.value.value is True
            ):
                html_arg = node.args[0] if node.args else None
                if html_arg is not None and _is_dynamic_html(html_arg, self.escapers):
                    self.hits.append(("UNSAFE_HTML_DYNAMIC", self._seg(node)))
        # MARKDOWN_DOLLAR_PAIR / HTML_LITERAL_BOLD (render layer only).
        if self.rel in _RENDER_LAYER:
            _raw_html = any(
                kw.arg == "unsafe_allow_html"
                and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.keywords
            )
            _text = node.args[0] if node.args else next(
                (kw.value for kw in node.keywords if kw.arg == "body"), None)
            if _raw_html:
                if (_text is not None
                        and any(_starts_with_block_tag(f) for f in _leading_fragments(_text, self._lookup))
                        and _has_literal_bold(_text, self._lookup)):
                    self.hits.append(("HTML_LITERAL_BOLD", self._seg(node)))
            elif isinstance(node.func, ast.Attribute):
                _flag = False
                if (node.func.attr in _MD_CALL_ATTRS and _text is not None
                        and (node.func.attr != "write"
                             or getattr(node.func.value, "id", None) == "st")
                        and "log" not in self._seg(node.func.value).lower()):
                    _flag = _static_dollar_count(_text, self._lookup) >= 2
                if not _flag:
                    _help = next((kw.value for kw in node.keywords if kw.arg == "help"), None)
                    _flag = _help is not None and _static_dollar_count(_help, self._lookup) >= 2
                if _flag:
                    self.hits.append(("MARKDOWN_DOLLAR_PAIR", self._seg(node)))
        # MIXED_TZ_PARSE — pd.to_datetime on a mixed-precision timestamptz
        # column without format="ISO8601". THIRD recurrence of one bug class
        # (2026-05-28, 2026-08-02, 2026-08-23 at eight sites at once), which is
        # what earns it a gate. pandas infers a strict format from the first
        # non-null value, so a column mixing microsecond and second precision —
        # which `trades.traded_at` genuinely does, raw-SQL rows vs Postgres
        # `now()` — silently coerces the non-matching rows to NaT. `utc=True`
        # alone does NOT fix it. Memory `feedback_pandas_mixed_tz_parsing`.
        _fn = node.func.attr if isinstance(node.func, ast.Attribute) else \
              getattr(node.func, "id", None)
        _has_iso = any(
            kw.arg == "format"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value == "ISO8601"
            for kw in node.keywords
        )
        if _fn == "to_datetime" and not _has_iso:
            # Scope to the known-mixed columns rather than every parse in the
            # repo — a false positive here costs a harmless extra kwarg, but a
            # broad rule would bury the signal.
            if "traded_at" in self._seg(node):
                self.hits.append(("MIXED_TZ_PARSE", self._seg(node)))
        # PCT_CHANGE_FILL_DEFAULT — `.pct_change(...)` without an explicit
        # `fill_method=` keyword. pandas 2.x defaults to fill_method="pad", which
        # forward-fills a NaN close into a fake 0.0 return (and spans an interior
        # gap); pandas 3 defaults to no fill. Production/CI run 2.3.3, the dev
        # laptop runs 3.x, so an implicit default gives different returns (and a
        # different beta / correlation / volatility) on the two. Pass
        # `fill_method=None` (the pandas-3 behaviour) everywhere. Only a literal
        # `fill_method=None` passes: `fill_method="pad"` pads on 2.x exactly like
        # the default and raises ValueError on pandas 3. Blind spots (accepted;
        # no repo code uses them): `getattr(df, "pct_change")()`, a method
        # reference such as `df.apply(pd.Series.pct_change)`, and `scripts/`,
        # which TARGETS does not scan.
        if _fn == "pct_change" and not any(
            kw.arg == "fill_method"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is None
            for kw in node.keywords
        ):
            self.hits.append(("PCT_CHANGE_FILL_DEFAULT", self._seg(node)))
        # `datetime.now().astimezone()` is tz-AWARE — the .astimezone() supplies
        # the offset, and aware-minus-aware arithmetic is correct regardless of
        # which zone each side carries. This visitor reaches the OUTER
        # .astimezone() call before recursing into the inner now(), so mark the
        # inner one safe here rather than flagging it below.
        if (isinstance(node.func, ast.Attribute)
                and node.func.attr == "astimezone"
                and isinstance(node.func.value, ast.Call)):
            self._tz_safe_calls.add(id(node.func.value))
        # NAIVE_UTCNOW / NAIVE_DATE_TODAY
        if isinstance(node.func, ast.Attribute):
            if node.func.attr == "utcnow":
                self.hits.append(("NAIVE_UTCNOW", self._seg(node)))
            elif node.func.attr == "today" and not node.args:
                # date.today() / datetime.today() — attribute call, no args.
                base = node.func.value
                base_name = getattr(base, "id", None) or getattr(base, "attr", None)
                if base_name in {"date", "datetime"}:
                    self.hits.append(("NAIVE_DATE_TODAY", self._seg(node)))
            elif node.func.attr == "now" and not node.args and not node.keywords:
                # datetime.now() with no tz argument — naive; datetime.now(tz)
                # with an argument is the correct form and must NOT be flagged.
                base = node.func.value
                base_name = getattr(base, "id", None) or getattr(base, "attr", None)
                if base_name in {"datetime"} and id(node) not in self._tz_safe_calls:
                    self.hits.append(("NAIVE_DATE_TODAY", self._seg(node)))
        self.generic_visit(node)


def policy_constants(tree: ast.AST) -> frozenset:
    """Names imported from `stock_analyzer.constants` into this module.

    EXTRACTED so it can be tested directly (2026-08-28 review). It was inline
    in `scan()`, and four separate mutations to it — dropping `asname`,
    requiring an exact module match, not passing the result through, and
    matching `ast.Import` instead of `ast.ImportFrom` — each took
    POLICY_DECISION_IN_RENDER to zero live hits while passing every test,
    because the tests hand-fed the visitor a constant set instead of exercising
    this. The rule's own implementation was violating the principle the rule
    exists to enforce: a decision that nothing can test.

    Collected up-front rather than during traversal, so the rule cannot depend
    on import statements happening to be visited before the comparisons using
    them.

    KNOWN LIMITS, deliberately not closed — this is a ratchet against
    accidental accretion, not an adversary barrier:
      * attribute form (`from stock_analyzer import constants` then
        `constants.X`, or `import stock_analyzer.constants as C`) collects
        nothing and takes the whole file dark. A one-line, invisible off-switch.
      * `from ...constants import *` yields the literal "*", which matches no
        comparison, with the same effect.
      * a threshold aliased through a local, read via getattr/a dict, or passed
        as a function argument is not a Compare against a collected name.
    The scan()-level tests in tests/test_check_antipatterns.py are what catch a
    collector that has silently stopped collecting; a zero-hit rule is GREEN,
    since the gate only fails on `n > allowed`.
    """
    return frozenset(
        (a.asname or a.name)
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module and n.module.endswith("constants")
        for a in n.names
    )


# The ONLY functions that count as escaping an interpolated value. Both escape
# at the render boundary; md_bold_to_html escapes FIRST and only then converts
# `**x**` to <b>, so its output carries no attacker-controlled markup either.
# safe_link qualifies because it escapes title, url AND style internally and
# only emits http/https hrefs (anything else becomes a plain <span>). It also
# collapses whitespace and entity-encodes markdown syntax ([ ] \ `) so the
# output cannot form a markdown link. ELEMENT CONTENT ONLY — never interpolate
# safe_link output inside an HTML attribute.
# safe_text is safe_html plus the same whitespace collapse and character
# references for $ [ ] \ ` that safe_link applies to a title.
_ESCAPING_HELPERS = frozenset({"safe_html", "md_bold_to_html", "safe_link", "safe_text"})


def escaping_names(tree: ast.AST) -> frozenset:
    """Local names bound to `stock_analyzer.util`'s escaping helpers.

    Resolved from the IMPORT, never from a hardcoded name list, for the same
    reason `policy_constants` does it: `app.py` imports these aliased
    (`safe_html as _safe_html`, `md_bold_to_html as _md_bold`), so a literal
    allowlist would miss them — and, more importantly, a hardcoded list would
    credit a LOCALLY-DEFINED `def safe_html(...)` that escapes nothing. Binding
    to the real import is what makes the credit mean something.

    UNDER-collection is safe and is left alone: the attribute form
    (`from stock_analyzer import util` then `util.safe_html(x)`) collects
    nothing, so those sites stay FLAGGED. A missed escaper costs a false
    positive.

    OVER-collection is the dangerous direction and is what the shadow subtraction
    below exists for (2026-08-28 review, BLOCKING finding). The set is
    module-wide and scope-blind, so an exemption was granted to a NAME rather
    than to a BINDING — and four bypasses worked: import-then-`def` the same
    name, import-then-rebind to a lambda, a PARAMETER shadowing the alias, and a
    function-local import whose name is reused as something else elsewhere. That
    last one was live in shape: `app.py` imports `safe_html as _sh` inside a
    function, while `_sh` is separately assigned six unrelated values elsewhere
    in the file. None happened to be callable, so nothing was actually missed —
    but the safety was coincidental on a name the codebase treats as disposable.

    So any name that is ALSO bound anywhere in the module — assigned, def'd,
    taken as a parameter, bound by `for`/`with`/`except`/walrus/comprehension —
    is dropped. Shadowing is rare for a genuine escaper alias and cheap to avoid;
    measured cost of this hardening was ZERO burn-down (286 either way).
    """
    bound = _module_bound_names(tree)
    return frozenset(
        (a.asname or a.name)
        for n in ast.walk(tree)
        # Exact match, not endswith(): `providers._util` also ends in "util" and
        # is imported here. It exports no escaper today, but on a rule that
        # GRANTS exemptions, breadth is the unsafe direction — the opposite of
        # policy_constants, where the same idiom is safe because it withholds.
        if isinstance(n, ast.ImportFrom) and n.module == "stock_analyzer.util"
        for a in n.names
        if a.name in _ESCAPING_HELPERS and (a.asname or a.name) not in bound
    )


def _module_bound_names(tree: ast.AST) -> set:
    """Every name the module binds by means OTHER than an import.

    Used to revoke an escaper alias that is also assigned, shadowed or reused,
    since the exemption must attach to a binding rather than to a spelling.
    """
    out: set = set()

    def _add_target(t: ast.AST) -> None:
        if isinstance(t, ast.Name):
            out.add(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for el in t.elts:
                _add_target(el)
        elif isinstance(t, ast.Starred):
            _add_target(t.value)

    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign,)):
            for t in n.targets:
                _add_target(t)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.For, ast.AsyncFor)):
            _add_target(n.target)
        elif isinstance(n, ast.NamedExpr):          # walrus
            _add_target(n.target)
        elif isinstance(n, ast.comprehension):
            _add_target(n.target)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            _add_target(n.optional_vars)
        elif isinstance(n, ast.arguments):
            for a in (*n.posonlyargs, *n.args, *n.kwonlyargs):
                out.add(a.arg)
            for a in (n.vararg, n.kwarg):
                if a is not None:
                    out.add(a.arg)
    return out


def scan() -> dict[str, Counter]:
    """{relpath: Counter({(rule, segment): count})} across all target files."""
    out: dict[str, Counter] = {}
    for path in TARGETS:
        if not path.exists():
            continue
        rel = path.relative_to(ROOT).as_posix()
        try:
            # utf-8-sig strips a leading BOM (app.py has one) — ast.parse rejects
            # a BOM as a non-printable char; harmless for non-BOM files.
            src = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(src, filename=str(path))
        except (OSError, SyntaxError) as exc:  # never false-block on a parse error
            print(f"⚠️  skipped {rel}: {exc}", file=sys.stderr)
            continue
        v = _Visitor(src, rel, policy_constants(tree), escaping_names(tree))
        v.visit(tree)
        if v.hits:
            out[rel] = Counter((rule, seg) for rule, seg in v.hits)
    return out


def _serialize(scanned: dict[str, Counter]) -> dict:
    # JSON can't key on tuples; store as rule\x1fsegment -> count per file.
    return {
        rel: {f"{rule}\x1f{seg}": n for (rule, seg), n in ctr.items()}
        for rel, ctr in sorted(scanned.items())
    }


def _load_baseline() -> dict[str, Counter]:
    if not BASELINE.exists():
        return {}
    raw = json.loads(BASELINE.read_text(encoding="utf-8"))
    out: dict[str, Counter] = {}
    for rel, entries in raw.get("instances", {}).items():
        ctr: Counter = Counter()
        for key, n in entries.items():
            rule, seg = key.split("\x1f", 1)
            ctr[(rule, seg)] = n
        out[rel] = ctr
    return out


def main() -> int:
    # Segments can contain non-ASCII (emoji in app.py f-strings); the default
    # Windows console codepage would raise UnicodeEncodeError mid-print. Force
    # utf-8 with replacement so the gate never false-crashes on output.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass

    scanned = scan()

    if "--list" in sys.argv:
        total = 0
        for rel, ctr in sorted(scanned.items()):
            for (rule, seg), n in sorted(ctr.items()):
                total += n
                print(f"{rel}: [{rule}] x{n}  {seg[:100]}")
        print(f"\n{total} instance(s) across {len(scanned)} file(s).")
        return 0

    if "--init" in sys.argv:
        BASELINE.write_text(
            json.dumps(
                {
                    "_comment": (
                        "Baseline snapshot of pre-existing anti-pattern instances "
                        "(check_antipatterns.py). Keyed on normalized AST source "
                        "segments so it survives line-number drift. Makes CI green "
                        "on day one so the gate catches only NEW instances. This is "
                        "a burn-down backlog, NOT a permanent skip — remove entries "
                        "as the underlying instances are fixed; never grow it to "
                        "silence a new finding. Regenerate: "
                        "python scripts/check_antipatterns.py --init"
                    ),
                    "instances": _serialize(scanned),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        n = sum(sum(c.values()) for c in scanned.values())
        print(f"Wrote baseline: {n} instance(s) across {len(scanned)} file(s).")
        return 0

    baseline = _load_baseline()
    drift: list[str] = []
    for rel, ctr in scanned.items():
        base = baseline.get(rel, Counter())
        for (rule, seg), n in ctr.items():
            allowed = base.get((rule, seg), 0)
            if n > allowed:
                drift.append(f"   {rel}: [{rule}] {seg[:120]}")

    if drift:
        print("❌ New anti-pattern instance(s) introduced:")
        for line in sorted(drift):
            print(line)
        print(
            "\nEach is a bug-class our audits keep re-finding. Fix at the source:\n"
            "  OFFLINE_SENTINEL_COLLAPSE → read with an explicit `is None` check "
            "(or stock_analyzer.util.get_or_offline), not `... or []`.\n"
            "  UNSAFE_HTML_DYNAMIC       → escape interpolated values before "
            "unsafe_allow_html (stock_analyzer.util.safe_html / html.escape).\n"
            "  POLICY_DECISION_IN_RENDER → a policy threshold compared inside app.py/cron_runner.py, "
            "which no test imports. Extract the decision into a pure function in stock_analyzer/ and "
            "test it there; leave the entrypoint as render-only wiring.\n"
            "  NAIVE_UTCNOW/DATE_TODAY   → use the NY-tz trading-day helper "
            "(stock_analyzer.market_time), not naive utcnow()/date.today().\n"
            "  MIXED_TZ_PARSE            → add format=\"ISO8601\"; utc=True "
            "ALONE does not fix mixed microsecond precision — it silently NaTs "
            "rows. This rule baselines at ZERO; do NOT --init past it.\n"
            "  MARKDOWN_DOLLAR_PAIR      → 2+ unescaped `$` in one markdown/caption/help string "
            "renders as LaTeX (the signs vanish). Escape each as a doubled backslash in source "
            "(f\"\\\\${x:,.0f}\"). st.metric needs no escape.\n"
            "  HTML_LITERAL_BOLD         → a literal `**bold**` in an unsafe_allow_html string that starts with a block tag (<div, <p, ...) prints "
            "the asterisks. Wrap the text in _md_bold(...) (stock_analyzer.util.md_bold_to_html).\n"
            "  PCT_CHANGE_FILL_DEFAULT   → pass fill_method=None to pct_change(): pandas 2.x (prod/CI) "
            "forward-fills a NaN close into a fake 0.0 return, pandas 3 (dev laptop) does not. "
            "This rule baselines at ZERO; do NOT --init past it.\n"
            "  DISCLAIMER_TEXT           → text that disclaims a decision (awareness only, informational only, "
            "context only, not a gate, never changes a recommendation, your call). The app decides, it does "
            "not inform: state the decision (or \"no decision\" and why). Existing sites are baselined and "
            "burn down with their batches; never --init to silence a new one.\n"
            "If an instance is genuinely acceptable, regenerate the baseline "
            "deliberately: python scripts/check_antipatterns.py --init\n"
        )
        return 1

    print("✅ No new anti-pattern instances vs. the baseline.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

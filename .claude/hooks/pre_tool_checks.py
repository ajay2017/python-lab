#!/usr/bin/env python3
"""Pre-tool-use hook: mechanically enforce hard rules #3, #4 and #5 from
CLAUDE.md, plus a regression-test gate on `git commit`/`git push`
(docs/testing-strategy.md).

  #3  never run the app locally
  #4  decision-engine-core / DB-write commits need an Opus review citation
  #5  `feat(` commits need Design = / Build = provenance trailers;
      `fix(` / `refactor(` / `perf(` commits need a Build = trailer

What this CANNOT do: prove a reviewer subagent actually ran. It verifies a
correctly-formatted citation is present. See CLAUDE.md "Review & test economy"
for the honesty caveat and the SubagentStop-hook upgrade path.

Pipeline-efficiency pass (2026-09-28, docs/plans/test-suite-optimization.md +
that day's CI/CD analysis session). Three changes here attack real, measured
waste in this same gate without weakening what it proves:
  - pytest now runs under `pytest-xdist` (-n <workers> --dist=loadgroup) whenever
    the venv has it installed, falling back to a correct serial run otherwise
    (a missing plugin is an environment gap, not a reason to fail the gate).
    Measured on this machine the day this shipped: 6397 tests, 474.37s serial
    vs ~190s parallel, IDENTICAL pass count both ways -- a real ~2.5x cut.
    First attempt (`-n auto` alone, default `--dist=load`) only reached
    306.45s: it silently defeated an in-process cache 5 slow tests in
    tests/test_check_antipatterns.py relied on (each real-repo AST scan is
    genuinely expensive, and a per-process cache can't be shared across
    xdist's separate worker processes without `--dist=loadgroup` +
    `@pytest.mark.xdist_group`, which is what actually closed the gap from
    306s to ~190s -- see that test file's own comments). Disclosed as
    measured, not assumed, per this project's own doc-integrity standard.
  - The pytest and antipattern subprocesses are now started together and only
    then waited on, so their wall-clock cost overlaps instead of stacking
    (previously fully sequential within one commit or push). Costs nothing:
    the antipattern scan (~25s; see _ANTIPATTERN_TIMEOUT_SEC) is far shorter
    than the suite, so by the time pytest's own wait returns its result is
    already sitting there.
  - A `git push` immediately following a commit that already passed BOTH
    gates in full, with no further edits, no longer re-runs them. The
    verified-tree marker is written ONLY when a PLAIN commit (no `-a`/
    `--amend` -- write-tree reflects the INDEX only, which isn't provably
    what those two forms actually commit) determined BOTH the pytest and
    antipattern gates were necessary for it AND both genuinely ran and
    passed -- never merely because the commit was plain (fixed 2026-10-02,
    docs/reviews/2026-10-02-review.md Critical #2: a docs-only, or any other
    gate-skipping, commit used to write this marker too, letting it silently
    "vouch" for a tree it never actually gated). At push time the marker's
    tree is compared against `HEAD^{tree}` AND the working tree is checked
    for any staged-uncommitted/unstaged/untracked file under a tested path
    (`stock_analyzer/`, `tests/`, `app.py`, `cron_runner.py`) -- a
    byte-identical tree is necessary but not sufficient, since pytest runs
    against the WORKING tree on disk, not the index the marker records (the
    second gap Critical #2 found: "same tree means same verdict" was false
    whenever uncommitted/untracked files differed from the index). Only when
    both checks agree does re-running prove nothing new. Any mismatch
    (further edits, an -a/--amend commit, a commit from outside this hook,
    or a dirty tested path) falls back to the original always-verify
    behaviour, unchanged.

Bypass hardening (2026-10-02, same review, Medium #5): `git commit -m "..."
<file>` with `<file>` unstaged now has `<file>` unioned into the effectively-
staged list (pathspecs are committed directly by git regardless of the
index -- `_get_staged_files` used to only read the index); and `git -C <dir>
commit` / `git -c <k>=<v> commit` (a git *global* option between `git` and
the subcommand) is now recognised as a commit/push invocation, where before
it matched neither the literal-adjacency regex nor this file's own tokenizer
and so skipped every gate silently.

FIX-FIRST follow-up (2026-10-02, same review pass, 4 blocking findings on the
above two changes -- see docs/reviews/2026-10-02-review.md Critical #2 /
Medium #4 / Medium #5):
  - `_has_git_subcommand` had REGRESSED past what the literal regex it
    replaced used to catch: it returned False outright on a `shlex.split`
    `ValueError` (an apostrophe inside a heredoc/here-string BODY, e.g.
    `git commit -F - <<'EOF'\n...it's...\nEOF`), on a path-qualified
    `/usr/bin/git commit`, and on a `bash -c "git commit ..."` wrapper --
    all of which the OLD literal-adjacency regex matched correctly. Now ORs
    three independent legs (literal regex, a global-option-tolerant regex,
    and the tokenized scan) -- any one saying True is enough, so the
    detector can only get WEAKER if all three miss, not if tokenization
    alone fails. `_is_plain_commit` likewise now returns False (not
    provably plain) on empty/unparseable tokens, rather than silently
    reading "I don't know" as "yes, plain".
  - The verified-tree marker's write condition had TWO more gaps past the
    commit-type/both-gates check: (a) at commit time, `write-tree` reflects
    the INDEX, but pytest runs the WORKING tree -- an unstaged/untracked
    tested-path change at the moment of commit meant the marker could vouch
    for a tree the suite never actually ran against; (b) at push time, a
    full re-run's marker-rewrite was unconditional on "the run was
    attempted", not on "both gates genuinely passed" -- a WARN-only
    antipattern outcome (couldn't be invoked) still rewrote the marker as
    if verified. Both closed: `_should_write_commit_time_marker`/
    `_should_write_push_time_marker` are the sole gates on each write site.
  - `-C <dir>` / `--git-dir` / `--work-tree` detection (Medium #5) only
    fixed WHETHER a redirected commit/push is recognised -- every other
    helper here (`_get_staged_files`, `_write_tree`, `_head_tree`,
    `_tested_paths_dirty`, pytest's own `tests/` relative path, the
    antipattern scan's `os.getcwd()`) still reads the HOOK's own cwd, never
    the redirected target, so the gates would silently evaluate the WRONG
    repo. `_cwd_redirect_mismatch` resolves both toplevels via
    `git ... rev-parse --show-toplevel` and BLOCKS outright (never attempts
    to gate the other repo) on any mismatch or unresolvable comparison.
    **Confirmed coverage, NOT exhaustive (2026-10-02 confirmation-pass
    finding, non-blocking #2):** this genuinely catches `-C <dir>`. It does
    NOT catch a bare `--git-dir <other>/.git` with no `--work-tree` --
    `--show-toplevel` resolves to the hook's own cwd in that shape, so the
    comparison trivially matches and the commit proceeds against the other
    repo's index while the gates check this one. `cd <dir> && git ...` is
    the same underlying risk and is also NOT caught. Both are separate,
    not-yet-built follow-ups -- do not read this function as closing every
    cwd-redirect shape.
  - The pathspec-bypass fix only caught a LITERAL repo-relative file-path
    argument -- a directory (`git commit -m x stock_analyzer`), `.`,
    `./`-prefixed paths, and `--pathspec-from-file=<file>` all still bypassed
    the gate exactly as before. `_get_staged_files` now additionally asks
    GIT what a pathspec/pathspec-file would actually touch
    (`git diff --name-only HEAD -- <pathspec>`), appended to (never
    replacing) the literal list.
"""
import datetime
import json
import os
import re
import shlex
import signal
import subprocess
import sys

# Seconds the full pytest suite may take before the hook calls it a hang. Sized
# at ~3x the WORST observed runtime so a merely-growing suite never blocks a
# commit as a false hang. See _finish_pytest.
#
# Re-tuned 2026-08-28: 300 was set against ~110s / 3573 tests on 2026-08-15.
# The suite is now 4500 tests, and observed runs that day ranged 75-130s (the
# 130s was under concurrent load, which is exactly the case that would trip a
# tight limit). At 300 the margin had fallen to ~2.3x.
#
# Why this matters more than it looks: the failure mode is not a slow commit,
# it is a PASSING suite being reported as a hang and blocking every commit —
# the precise false-block the 2026-08-27 fail-closed flip was designed to avoid,
# arriving by a different route. Under-sizing this quietly converts the safety
# net into an outage.
#
# 3x of 130s is 390; rounded to 450 for runway, because the suite grew ~26% in
# under two weeks and re-tuning a timeout weekly is its own failure mode. The
# cost of the larger value is bounded and one-directional: a GENUINE hang wastes
# 7.5 minutes once, rather than a false one blocking work indefinitely.
#
# 2026-09-28 note, not yet acted on: this run against 6397 tests measured
# 474.37s serial / ~190s parallel with -n auto --dist=loadgroup (see module
# docstring) — comfortably back over a 2x margin against 450, so the parallel
# change if anything widened this margin rather than thinning it. Left
# unchanged here anyway because re-tuning a threshold from one measurement is
# exactly the guessing this file's own history warns against; revisit if a
# future session observes parallel runs actually approaching 450s.
#
# 2026-10-13: one DID -- a pre-commit run timed out at 450s (a false hang:
# no stray process, and the same suite measured 270s parallel minutes later,
# 7825 tests, under concurrent load). Fixed at the CAUSE rather than by moving
# this number: the single slowest test (the real-repo antipattern scan, 184s,
# which xdist cannot split) spent half its time in ast.get_source_segment
# re-splitting app.py per call. After that fix: 7860 passed in 191s parallel,
# slowest test 122s -- back to ~2.4x margin. Left at 450 for the reason above.
#
# 2026-10-27: raised 450 -> 900 (owner decision). The suite is now ~11,070
# tests; measured that day: 387s parallel on AC, 546s parallel (the
# implementer's full run), and two pre-commit runs on battery timed out at
# 450 with no stray process (false hangs, the failure mode described above).
# 450 was below the worst completed run on record, so no margin was left.
# 900 is ~1.58x that run (571s, 2026-10-19, 9557 tests; 546s on 10-27) and
# ~2.3x the AC run; the 10-27 battery runs' true duration is unmeasured
# (>450s). Short of the 3x rule above, a deliberate trade against a genuine
# hang costing 15 minutes. Revisit on a completed run >= ~600s or any timeout
# at 900, and cut the slowest tests (`pytest --durations=40`) rather than
# raising this again (superseded 2026-12-11 by the owner's raise; see below). Run hook-bearing `git commit` / `git push` from Claude
# Code with run_in_background: its foreground cap (600s) is below this, and a
# tool kill skips _kill_process_tree and the last-hook-block.log write.
#
# 2026-10-30: the gate now runs THREE QUARTERS of the cores (`_pytest_worker_count`,
# was `-n auto`) at reduced priority so the owner's machine keeps headroom, so
# wall time lengthens (roughly 4/3x the worker-bound part). If completed runs approach
# ~600 s, trim the slowest tests first; if a quiet 9-worker run still passes
# ~600 s (or a loaded one ~780 s), raising the workers or this cap is an owner
# call. DRISHTA_HOOK_PYTEST_WORKERS overrides the worker count for a one-off.
#
# 2026-12-11: raised 900 -> 1500 (owner decision, option (a) of three: raise the cap /
# drop to 4 workers / leave it). The suite is now ~24,800 tests at the owner's
# DRISHTA_HOOK_PYTEST_WORKERS=5. Completed green runs that day: 666 s, 893 s (an
# idle laptop, 7 s under the old cap) and 652 s; memory-bound runs (free RAM under
# 1 GB, 5 workers at ~1.2-2.3 GB each) timed out at 900 three times, and one ran
# to completion in 1709 s. 1500 is ~1.7x the slowest idle green run. A real hang
# now costs 25 minutes instead of 15, the accepted trade. Trimming the slowest
# tests (bug register HookNearCap) is still the way to win the margin back.
# Memory-bound runs still exceed 1500 (the 1709 s run): the fix for those is not
# running other suites or heavy apps during the hook, not a higher cap (superseded
# 2026-12-17, below).
#
# 2026-12-17: raised 1500 -> 2400 (owner decision, after two timeouts). The suite is
# now ~28,460 tests. The TrendHeldBuys commit's hook timed out at 1500 twice (19:32
# and 20:28 ET) with no other test run or agent of the lead's in flight, and no
# python process left after the first one (Get-Process); the
# same tree's full suite then ran green by hand in 898 s at normal priority, 5
# workers (28456 passed). Likely cause (inferred, not measured inside the hook): the
# hook's below-normal priority loses CPU to other load. After the first timeout,
# Win32_Processor read 43-45% load with no python running, and Get-Process showed
# logioptionsplus_agent (Logitech Options+) at ~39,800 CPU-seconds. So the hook's
# wall time can run well past a normal-priority run. 2400 is ~2.7x that 898 s run.
# A real hang now costs 40 minutes, the accepted trade. Trimming the slowest tests
# (bug register HookNearCap; that night's slowest test, an app.py AST walk in
# tests/test_sell_check_3c_c7.py, took 208 s) is still the way to win the margin back.
_PYTEST_TIMEOUT_SEC = 2400

# The antipattern scan's own limit. It FAILS OPEN on timeout (reported as
# "SKIPPED" in the pass line, commit allowed), so a too-tight value does not
# block -- it silently stops guarding. Was a bare 60: on 2026-10-13 the scan
# measured 57s standalone before the _source_segment fix (25s after), and it
# runs CONCURRENTLY with the full suite's workers, which is exactly when it is
# slowest. _run_gates_concurrently starts both together but waits on pytest
# FIRST, so this timer only starts once pytest's wait returns -- the scan
# effectively gets pytest's runtime PLUS this. On a normal commit it has long
# finished by then and the value costs nothing; the only case it is the real
# wait is pytest returning early (a fast failure / collection error) while the
# scan hangs -- at most +90s over the old 60. A scan-only run cannot occur:
# _touches_scanned_code's paths are a subset of _touches_tested_code's.
_ANTIPATTERN_TIMEOUT_SEC = 150

# Durable record of a pytest-gate fail-open (2026-08-27 finding): the single
# stderr line _finish_pytest prints when ok is None is easy to miss and
# leaves no trace once the terminal scrolls -- which is how a fail-open can
# go unnoticed (see the 77205a5 incident). Gitignored: a machine-local
# diagnostic, not repo content.
_VENV_FAIL_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".venv_fail_open.log")

# Records the last `git write-tree` / `HEAD^{tree}` SHA that already passed
# whichever of the pytest/antipattern gates a PLAIN commit determined it
# needed. Gitignored (machine-local, and content-addressed so it's only ever
# useful on the checkout that produced it).
_VERIFIED_TREE_MARKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".last_verified_tree.json")


def _log_venv_fail_open(detail: str) -> None:
    """Append one line recording a pytest-gate fail-open. Never raises --
    a logging failure must not compound an already-degraded run."""
    try:
        with open(_VENV_FAIL_LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat()}\t{os.getcwd()}\t{detail}\n")
    except Exception:
        pass


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    command = data.get("tool_input", {}).get("command", "")
    if not command:
        sys.exit(0)

    # Hard rule #3: Never run the app locally
    if re.search(r"\bstreamlit\s+run\b", command, re.IGNORECASE):
        print(
            "BLOCKED (Hard rule #3): App runs on Railway (drishta.up.railway.app), not locally.\n"
            "Push to `main` and wait ~2 min for auto-redeploy, then hard-refresh (Ctrl+F5).",
            file=sys.stderr,
        )
        sys.exit(2)

    is_commit = _has_git_subcommand(command, "commit")
    is_push = _has_git_subcommand(command, "push")

    # cwd/`-C`-redirect mismatch (2026-10-02 review, Blocking 3): every git
    # helper below reads the HOOK's own cwd, never a `-C`/`--git-dir`/
    # `--work-tree` redirect target -- so if one is present and points
    # somewhere else, every subsequent check would silently evaluate the
    # WRONG repo. Refuse outright rather than attempt to gate the other
    # directory. See _cwd_redirect_mismatch's docstring for what this does
    # NOT catch (a plain `cd <dir> &&`).
    if is_commit and _cwd_redirect_mismatch(_tokens(command, "commit")):
        print(
            "BLOCKED (workflow gates): this `git commit` redirects to a different "
            "working tree than the one this hook is running in (a `-C <dir>` / "
            "`--git-dir` / `--work-tree` global option) -- every gate here reads "
            "ITS OWN cwd, so it would silently evaluate the wrong checkout. Run "
            "this command from inside the target checkout instead.\n"
            "(Note: `cd <dir> && git commit ...` is the same underlying risk and "
            "is NOT caught by this check -- a separate, not-yet-built follow-up.)",
            file=sys.stderr,
        )
        sys.exit(2)
    if is_push and _cwd_redirect_mismatch(_tokens(command, "push")):
        print(
            "BLOCKED (workflow gates): this `git push` redirects to a different "
            "working tree than the one this hook is running in (a `-C <dir>` / "
            "`--git-dir` / `--work-tree` global option) -- every gate here reads "
            "ITS OWN cwd, so it would silently evaluate the wrong checkout. Run "
            "this command from inside the target checkout instead.\n"
            "(Note: `cd <dir> && git push ...` is the same underlying risk and "
            "is NOT caught by this check -- a separate, not-yet-built follow-up.)",
            file=sys.stderr,
        )
        sys.exit(2)

    # Hard rule #4: Commits touching gate files require an Opus review citation
    if is_commit:
        staged = _get_staged_files(command)
        triggered = _gate_files_staged(staged)
        message = _commit_message_text(command)
        tokens = _tokens(command)

        # An unresolvable message (editor-driven commit, `-F -` heredoc, a
        # mis-encoded file) fails CLOSED for the citation gate but OPEN for the
        # provenance gate -- "" doesn't start with "feat". Say so out loud
        # rather than let a policy check evaporate silently.
        if not message.strip():
            print(
                "WARNING (workflow gates): could not read this commit's message "
                "(editor-driven commit, `-F -` heredoc, or an unreadable/mis-encoded "
                "file), so the provenance checks (feat( Design/Build and "
                "fix(/refactor(/perf( Build) were SKIPPED. Use "
                "`-F <file>` or `-m` if this is one of those commits.",
                file=sys.stderr,
            )

        if triggered:
            if not _has_review_citation(message):
                print(
                    f"BLOCKED (Hard rule #4): Staged gate file(s) {triggered} require an Opus review before commit.\n"
                    "Invoke the `reviewer` subagent first, then cite its verdict in the commit body as:\n"
                    "  Review = Opus reviewer (<resolved model>): SHIP, 0 blocking; <notes>\n"
                    "e.g.  Review = Opus reviewer (Opus 5.5): SHIP, 0 blocking; verified offline sentinels\n"
                    "On its own line; the model must be an Opus (copy the reviewer's own MODEL: line);\n"
                    "the final verdict must be SHIP, 0 blocking -- after a FIX-FIRST, send the fix back\n"
                    "for a confirming round rather than citing FIX-FIRST.\n"
                    "(`--amend --no-edit` cannot be verified since the message is unreadable here --\n"
                    "re-supply the existing body via `-F` if HEAD already carries a valid citation.)",
                    file=sys.stderr,
                )
                sys.exit(2)

        # Plan/build provenance (2026-08-15): a `feat(` commit must state who
        # designed it and who built it, so the workflow split is auditable in
        # git history rather than only in a session transcript. "lead" is an
        # accepted answer -- this forces a deliberate statement, not a handoff.
        if _is_feature_commit(message):
            missing = _missing_provenance_trailers(message)
            if missing:
                print(
                    f"BLOCKED (workflow provenance): feature commit is missing {' and '.join(missing)} trailer(s).\n"
                    "Add to the commit body:\n"
                    "  Design = planner (<model>): <verdict>   OR   Design = lead -- <why no planner>\n"
                    "  Build  = implementer (<model>)          OR   Build  = lead -- <why no implementer>\n"
                    "Per CLAUDE.md: new user-facing features route design through `planner` (Opus) and\n"
                    "the build through `implementer` (Sonnet) so the author is not the reviewer.",
                    file=sys.stderr,
                )
                sys.exit(2)

        # Build attestation (owner decision 2026-10-15): every code-changing
        # commit type records who built it. Design is NOT required here.
        if _is_build_attested_commit(message) and _missing_build_trailer(message):
            print(
                "BLOCKED (workflow provenance): fix(/refactor(/perf( commit is missing the Build trailer.\n"
                "Add to the commit body:\n"
                "  Build  = implementer (<model>)   OR   Build  = lead -- <why no implementer>\n"
                "Per CLAUDE.md: scoped, decided fixes route through `implementer` (Sonnet) by\n"
                "default; `lead` is accepted but must be a deliberate, recorded statement.",
                file=sys.stderr,
            )
            sys.exit(2)

        # Regression-test + recurring-defect gates (docs/testing-strategy.md):
        # block the commit if `pytest tests/` fails or check_antipatterns.py
        # finds a new instance, scoped to commits that actually touch
        # in-scope code so an unrelated docs-only commit isn't slowed down.
        # Started together (not one-after-the-other) so their wall-clock cost
        # overlaps -- see the module docstring's 2026-09-28 note.
        need_pytest = _touches_tested_code(staged)
        need_antipattern = _touches_scanned_code(staged)
        both_gates_passed = False
        if need_pytest or need_antipattern:
            results = _run_gates_concurrently(need_pytest, need_antipattern)
            _apply_gate_results(results, "commit", "committing")
            # _apply_gate_results exits(2) on any blocking outcome, so reaching
            # this line means nothing blocked -- but "didn't block" is NOT the
            # same as "both gates ran and passed" (see _both_gates_passed).
            both_gates_passed = _both_gates_passed(need_pytest, need_antipattern, results)

        # Record the tree as "verified" ONLY when this commit determined BOTH
        # gates were necessary for it AND both genuinely ran and passed --
        # never on a bare plain-commit-type basis alone. A commit that needed
        # no gate at all (e.g. docs-only), needed only one of the two, or saw
        # the antipattern gate fail to invoke, must not "vouch" for the tree
        # at push time (2026-10-02 review, Critical #2). Also still requires a
        # PLAIN commit (write-tree reflects the index only, which `-a`/
        # `--amend` don't provably match), AND a working tree with no
        # unstaged/untracked tested-path change right now -- write-tree
        # reflects the INDEX, but pytest just ran against the WORKING tree on
        # disk, so a dirty tested path means this commit's own gate run does
        # not actually describe the tree about to be recorded (2026-10-02
        # review FIX-FIRST pass, Blocking 2a). See _should_write_commit_time_marker.
        if _should_write_commit_time_marker(both_gates_passed, tokens):
            tree = _write_tree()
            if tree:
                _write_verified_tree(tree)

    # Always re-check before push, regardless of which files are in the
    # commits being pushed -- push sends whatever HEAD currently is, so one
    # suite run against the working tree covers it. Catches the case where a
    # commit landed before this gate existed, or from another session/tool
    # (true again as of 2026-10-02: a gate-skipping commit can no longer
    # overwrite the marker to vouch for an ungated tree -- see Critical #2).
    # EXCEPT: if HEAD's tree is byte-identical to the tree a commit-time run
    # already verified BOTH gates for in full, AND the working tree has no
    # staged-uncommitted/unstaged/untracked file under a tested path, running
    # again proves nothing new (see module docstring) -- skip and say so.
    # Tree-identity alone is NOT sufficient: pytest runs against the WORKING
    # tree on disk, not the index `write-tree` recorded, so a dirty tested
    # path can diverge from what the marker actually verified even with an
    # unchanged HEAD.
    if is_push:
        head_tree = _head_tree()
        verified_tree = _read_verified_tree()
        dirty = _tested_paths_dirty()
        if head_tree and verified_tree and head_tree == verified_tree and not dirty:
            print(
                "INFO (workflow gates): HEAD's tree already passed the pytest+antipattern "
                "gates IN FULL at commit time (both gates ran and passed, not merely "
                "skipped), and no tested path has an uncommitted/untracked change since -- "
                "skipping a second, identical full run. Any further edit, an -a/--amend "
                "commit, a commit from outside this hook, or a dirty tested path forces a "
                "full re-run.",
                file=sys.stderr,
            )
        else:
            results = _run_gates_concurrently(True, True)
            _apply_gate_results(results, "push", "pushing")
            # Only vouch for HEAD's tree when both gates GENUINELY ran and
            # passed -- not merely because the full run was attempted.
            # `_apply_gate_results` already exits(2) on any blocking outcome,
            # but a WARN-only antipattern result (ok is None, couldn't be
            # invoked) does not block, and previously still rewrote the
            # marker as if verified (2026-10-02 review FIX-FIRST pass,
            # Blocking 2b). Also require `not dirty` (confirmation-pass
            # non-blocking #1): pytest here ran against the WORKING tree,
            # which `dirty` (computed above, before this full run) already
            # confirmed was NOT clean on a tested path -- without this check,
            # a dirty-but-passing push would vouch for HEAD's tree even
            # though HEAD itself, in isolation, was never actually tested
            # (e.g. the dirt gets reverted/stashed before a retried push,
            # which would then wrongly skip re-verification).
            if head_tree and not dirty and _should_write_push_time_marker(results):
                _write_verified_tree(head_tree)

    sys.exit(0)


def _both_gates_passed(need_pytest: bool, need_antipattern: bool, results: dict) -> bool:
    """True ONLY when a commit determined BOTH the pytest and antipattern
    gates were necessary for it AND both genuinely ran and returned a literal
    `True` -- not merely "didn't block". `_apply_gate_results` already exits
    the process on any blocking outcome, but "reached past that call" is a
    weaker claim than "both gates verified this tree": the antipattern
    gate's `ok is None` (couldn't be invoked at all, e.g. a missing
    interpreter) only WARNS, it never blocks, and a commit that only needed
    ONE of the two gates never ran the other at all. This is the sole
    condition under which the verified-tree marker may be written (2026-10-02
    review, Critical #2) -- extracted to its own function so the decision is
    unit-testable without invoking `main()`/spawning real gate subprocesses."""
    return (
        need_pytest and need_antipattern
        and results.get("pytest", (None, None))[0] is True
        and results.get("antipattern", (None, None))[0] is True
    )


def _should_write_commit_time_marker(both_gates_passed: bool, tokens: list) -> bool:
    """Whether a commit-time run may vouch for the tree via `write-tree`.

    Requires ALL THREE: both gates genuinely ran and passed
    (`both_gates_passed`, see `_both_gates_passed`), a PLAIN commit
    (`_is_plain_commit` -- `write-tree` reflects the INDEX only, which `-a`/
    `--amend` don't provably match), AND a working tree with no unstaged/
    untracked change under a tested path right now
    (`_tested_paths_dirty(include_staged=False)` -- staged-but-uncommitted
    changes are deliberately excluded here, since they're exactly what's
    being committed and are expected to differ from the pre-commit state;
    only UNSTAGED/UNTRACKED dirt means pytest, which ran against the WORKING
    tree on disk, saw something `write-tree`'s INDEX snapshot does not
    record). Extracted to its own function so this decision is unit-testable
    without invoking `main()` (2026-10-02 review FIX-FIRST pass, Blocking 2a).
    """
    return (
        both_gates_passed
        and _is_plain_commit(tokens)
        and not _tested_paths_dirty(include_staged=False)
    )


def _should_write_push_time_marker(results: dict) -> bool:
    """Whether a push-time full gate run may vouch for HEAD's tree -- only
    when BOTH gates genuinely ran and passed (`_both_gates_passed`), never
    merely because the full run was attempted. `_apply_gate_results` already
    exits(2) on any blocking outcome, so by the time this is checked the
    push itself has already succeeded past that call; this only governs
    whether the marker gets (re)written. A WARN-only antipattern outcome
    (couldn't be invoked at all) does not block the push, but it also did
    not verify anything, so it must not write a marker either (2026-10-02
    review FIX-FIRST pass, Blocking 2b)."""
    return _both_gates_passed(True, True, results)


def _apply_gate_results(results: dict, noun: str, gerund: str) -> None:
    """Prints BLOCKED/WARNING messages for gate results already computed
    (by _run_gates_concurrently) and exits 2 if anything blocks. Decoupled
    from execution so the same reporting logic serves the commit and push
    paths without duplicating message text."""
    blocking = False

    if "pytest" in results:
        ok, detail = results["pytest"]
        if ok is False:
            print(
                f"BLOCKED (regression suite failing): `pytest tests/` did not pass.\n"
                f"{detail}\n"
                f"Fix the failure (or update the test if this is a deliberate policy "
                f"change) before {gerund}.",
                file=sys.stderr,
            )
            blocking = True
        elif ok is None:
            # Fail-CLOSED (2026-08-27, superseding the prior warn-only behaviour):
            # a suite that couldn't run at all is not a softer case than one that
            # ran and failed -- it's the SAME "I have zero signal" state, and this
            # project's own stated position is that the deterministic gates ARE
            # the real pre-deploy safety net.
            print(
                f"BLOCKED (no verified environment): could not run the regression suite -- "
                f"this {noun} cannot proceed.\n"
                f"{detail}\n"
                f"The app's only pre-deploy safety net cannot verify this change at all before "
                f"{gerund} -- not \"probably fine\", genuinely unknown.\n"
                f"Fix: run `pip install -r requirements-dev.txt` in a `.venv` reachable from "
                f"here (the main checkout's .venv is used automatically from a git worktree), "
                f"then retry.",
                file=sys.stderr,
            )
            blocking = True

    if "antipattern" in results:
        ok, detail = results["antipattern"]
        if ok is False:
            print(
                f"BLOCKED (new anti-pattern introduced): scripts/check_antipatterns.py "
                f"found a NEW instance of a recurring bug-class.\n"
                f"{detail}\n"
                f"Fix at the source (see the script's guidance), or — if genuinely "
                f"acceptable — regenerate the baseline deliberately "
                f"(python scripts/check_antipatterns.py --init) before {gerund}.",
                file=sys.stderr,
            )
            blocking = True
        elif ok is None:
            print(f"WARNING: could not run the anti-pattern gate ({detail}) -- not blocking {noun}.", file=sys.stderr)

    if blocking:
        sys.exit(2)


def _run_gates_concurrently(need_pytest: bool, need_antipattern: bool) -> dict:
    """Starts whichever of the pytest/antipattern gates are needed at (almost)
    the same time, so their wall-clock cost overlaps instead of stacking. The
    two are independent subprocesses with no shared state; the antipattern
    scan (~25s; ceiling _ANTIPATTERN_TIMEOUT_SEC, timed from AFTER pytest's
    wait returns) is well under pytest's runtime, so nothing is lost even when
    pytest fails slowly -- by the time pytest's own wait returns, the
    antipattern process has almost always already finished.

    Returns {'pytest': (ok, detail), 'antipattern': (ok, detail)} for
    whichever gates were requested; missing keys mean "not requested," not
    "passed" -- callers must gate on `need_pytest`/`need_antipattern`, not on
    key presence.
    """
    pytest_proc = pytest_start_err = None
    anti_proc = anti_start_err = None
    if need_pytest:
        pytest_proc, pytest_start_err = _start_pytest()
    if need_antipattern:
        anti_proc, anti_start_err = _start_antipatterns()

    results: dict = {}
    if need_pytest:
        results["pytest"] = _finish_pytest(pytest_proc, pytest_start_err)
    if need_antipattern:
        results["antipattern"] = _finish_antipatterns(anti_proc, anti_start_err)
    return results


def _xdist_available(py: str) -> bool:
    """Whether pytest-xdist is importable in this interpreter -- checked live
    rather than assumed from requirements-dev.txt, since a .venv created
    before pytest-xdist was added won't have it until the next
    `pip install -r requirements-dev.txt`. Missing it is an environment gap,
    not a code problem, so the gate falls back to a correct serial run
    instead of failing `-n auto` as a pytest usage error."""
    try:
        r = subprocess.run([py, "-c", "import xdist"], capture_output=True, timeout=15)
        return r.returncode == 0
    except Exception:
        return False


_HOOK_PYTEST_WORKERS_ENV = "DRISHTA_HOOK_PYTEST_WORKERS"


def _pytest_worker_count() -> int:
    """xdist worker count for the gate: the env override if it parses to an
    int >= 1, else three quarters of the cores (floor 2) so the machine keeps
    headroom while a run stays well inside _PYTEST_TIMEOUT_SEC."""
    raw = os.environ.get(_HOOK_PYTEST_WORKERS_ENV, "").strip()
    try:
        n = int(raw)
        if n >= 1:
            return n
    except ValueError:
        pass
    return max(2, (os.cpu_count() or 2) * 3 // 4)


def _pytest_args(py: str) -> list:
    args = [py, "-m", "pytest", "tests/", "-q"]
    if _xdist_available(py):
        # --dist=loadgroup: behaves exactly like the default `load` balancing
        # for the vast majority of (ungrouped) tests, but additionally honours
        # `@pytest.mark.xdist_group(...)` so a handful of tests that share an
        # in-process cache (tests/test_check_antipatterns.py's real-repo scan)
        # land on the same worker instead of each re-paying that cost --
        # `-n auto` alone (--dist=load, the xdist default) ignores the marker
        # entirely and silently defeats that caching (found 2026-09-28).
        # Worker count (2026-10-30): 3/4 of the cores, not `auto`, so a commit /
        # push does not peg the owner's whole machine; override with
        # DRISHTA_HOOK_PYTEST_WORKERS (see _pytest_worker_count).
        args += ["-n", str(_pytest_worker_count()), "--dist=loadgroup"]
    return args


def _lower_priority() -> None:
    """POSIX preexec hook: nice the child (and so its xdist workers). Never raises."""
    try:
        os.nice(10)
    except Exception:
        pass


def _start_process(args: list):
    # encoding/errors explicit (2026-10-02 review M4 follow-up, see
    # feedback_subprocess_text_mode_locale_codec): text=True alone
    # decodes with the LOCALE codec (cp1252 on Windows), which can
    # crash on a pytest failure message containing non-ASCII bytes --
    # these call sites only decide pass/fail on returncode today, so a
    # crash here wouldn't flip a verdict, but it would lose the actual
    # failure detail printed to the user. Applied to all subprocess
    # call sites in this file for the same reason, not just this one.
    # POSIX: a new session/process group so a timeout can killpg the whole
    # pytest tree (xdist workers included). Windows needs no flag for that --
    # taskkill /T walks the parent-pid tree (see _kill_process_tree).
    # 2026-10-30: reduced priority (Windows BELOW_NORMAL class / POSIX nice 10;
    # children inherit it). A priority failure falls back to a normal start.
    if os.name == "nt":
        low = {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)}
        plain: dict = {}
    else:
        low = {"start_new_session": True, "preexec_fn": _lower_priority}
        plain = {"start_new_session": True}
    for extra in (low, plain):
        try:
            return subprocess.Popen(
                args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", **extra,
            )
        except Exception:
            if extra is plain:
                return None
    return None


def _kill_process_tree(proc) -> None:
    """Kills `proc` AND its descendants; never raises. 2026-10-19 incident:
    pytest runs with `-n auto`, and plain proc.kill() (TerminateProcess on
    Windows) kills only the controller -- 4 xdist workers survived a timeout,
    kept burning CPU and held files open in the snapshot worktree (the adapter
    then failed to remove it, and the next attempt ran slower). Falls back to
    proc.kill() if the tree kill raises or is unavailable."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True, timeout=30,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def _finish_process(proc, timeout: int):
    """Waits on an already-started Popen up to `timeout` seconds. Returns
    (returncode, stdout, stderr); returncode is None on a timeout (stderr is
    the sentinel "__timeout__") or a wait-time error (stderr carries detail)."""
    if proc is None:
        return None, "", "process failed to start"
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, stdout or "", stderr or ""
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return None, "", "__timeout__"
    except Exception as e:
        return None, "", f"error: {e}"


def _start_pytest():
    """Starts the pytest gate without waiting on it. Returns (Popen | None,
    detail-if-None)."""
    py = _find_python()
    if not py:
        detail = ".venv python not found -- run `pip install -r requirements-dev.txt` in .venv"
        _log_venv_fail_open(detail)
        return None, detail
    return _start_process(_pytest_args(py)), None


def _finish_pytest(proc, start_detail: str | None):
    """Returns (True, "") on pass, (False, detail) on failure or timeout,
    (None, detail) when the suite couldn't be invoked at all (missing venv).

    A timeout blocks deliberately (it is NOT downgraded to a warning): at
    _PYTEST_TIMEOUT_SEC the suite has a large margin over its normal runtime
    (see that constant's own comment for the measured baseline), so exceeding
    it means a genuine hang, worth stopping a commit for.
    """
    if proc is None:
        return None, start_detail
    rc, out, err = _finish_process(proc, _PYTEST_TIMEOUT_SEC)
    if rc is None:
        if err == "__timeout__":
            return False, (
                f"pytest timed out after {_PYTEST_TIMEOUT_SEC}s -- investigate a hang "
                "before proceeding (see _PYTEST_TIMEOUT_SEC's comment for the measured baseline)"
            )
        detail = f"could not invoke pytest ({err})"
        _log_venv_fail_open(detail)
        return None, detail
    if rc == 0:
        return True, ""
    tail = "\n".join((out or "").strip().splitlines()[-15:])
    return False, tail


def _start_antipatterns():
    script = os.path.join(os.getcwd(), "scripts", "check_antipatterns.py")
    if not os.path.isfile(script):
        return None, "scripts/check_antipatterns.py not found"
    py = _find_python() or sys.executable  # pure stdlib -- any python works
    return _start_process([py, script]), None


def _finish_antipatterns(proc, start_detail: str | None):
    """Returns (True, "") when clean, (False, detail) on a new instance,
    (None, detail) when the gate couldn't run (missing script/python)."""
    if proc is None:
        return None, start_detail
    rc, out, err = _finish_process(proc, _ANTIPATTERN_TIMEOUT_SEC)
    if rc is None:
        if err == "__timeout__":
            return None, f"anti-pattern gate timed out after {_ANTIPATTERN_TIMEOUT_SEC}s"
        return None, f"could not invoke the gate ({err})"
    if rc == 0:
        return True, ""
    return False, "\n".join((out or "").strip().splitlines()[-20:])


def _is_plain_commit(tokens: list) -> bool:
    """True when this commit carries neither `-a`/`--all` nor `--amend` --
    the only case where `git write-tree` (which reflects the current INDEX)
    is provably the tree the resulting commit will actually have. `-a`
    stages tracked-but-unstaged changes as part of the commit itself, and
    `--amend` combines the index with HEAD's own commit in a way this hook
    doesn't reproduce -- both fall back to always-verify-on-push instead of
    risking a false "already verified" match.

    Empty/unparseable `tokens` (e.g. `shlex.split` raised `ValueError`) is
    UNKNOWN, not "no flags present" -- unknown must never be read as
    provably plain (2026-10-02 review FIX-FIRST pass, Blocking 1): silently
    returning True here let an unparseable commit still write the
    verified-tree marker."""
    if not tokens:
        return False
    return not _has_flag(tokens, "a", "--all") and "--amend" not in tokens


def _write_tree() -> str | None:
    """The SHA `git commit` would give the resulting tree for a PLAIN commit
    of the current index. None on any git error -- callers must treat that as
    "don't record a verification," never as an empty-but-valid tree."""
    try:
        r = subprocess.run(
            ["git", "write-tree"], capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",
        )
        out = r.stdout.strip()
        return out if r.returncode == 0 and out else None
    except Exception:
        return None


def _head_tree() -> str | None:
    """The current HEAD commit's tree SHA. None if there's no HEAD yet (a
    brand-new repo) or on any git error -- callers must treat that as
    "can't compare, fall back to a full run," never as a match."""
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD^{tree}"], capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",
        )
        out = r.stdout.strip()
        return out if r.returncode == 0 and out else None
    except Exception:
        return None


def _read_verified_tree() -> str | None:
    try:
        with open(_VERIFIED_TREE_MARKER, encoding="utf-8") as f:
            tree = json.load(f).get("tree")
        return tree if isinstance(tree, str) and tree else None
    except Exception:
        return None


def _write_verified_tree(tree: str) -> None:
    """Records that `tree` (a git tree SHA) already passed whichever of the
    pytest/antipattern gates were determined necessary for it. Best-effort --
    a failure to write must never block or fail a commit/push; it just means
    the next push re-verifies in full, the original, safe default."""
    try:
        with open(_VERIFIED_TREE_MARKER, "w", encoding="utf-8") as f:
            json.dump({"tree": tree, "verified_at": datetime.datetime.now().isoformat()}, f)
    except Exception:
        pass


# Paths the pytest/antipattern gates actually scan -- mirrors
# _touches_tested_code/_touches_scanned_code's own definition of "in scope".
# Used only to decide whether a push-time marker match is still trustworthy
# (see _tested_paths_dirty); it is deliberately the UNION of both gates'
# scopes (tests/ included even though the antipattern gate never scans it)
# since either gate's result could be stale if its own inputs changed.
_TESTED_PATH_FILES = ("app.py", "cron_runner.py")
_TESTED_PATH_PREFIXES = ("stock_analyzer/", "tests/", ".claude/hooks/")

# Config/gate-definition files outside those paths whose change can alter what
# the suite or the antipattern scan concludes (audit 2026-10-11, Low-C: an
# `addopts --deselect` commit to pytest.ini silently disabled a test with no
# gate run at all). The suite tests the antipattern script and asserts the
# real repo is green against its baseline and that check_constants_documented
# passes against its allowlist -- so editing any of these is a test-relevant
# change, and an edited baseline/allowlist is exactly how a new violation
# could be hidden. Mirrors .github/workflows/tests.yml's path filters, which
# already cover pytest.ini and both requirements files. railway.cron.toml is
# pinned by tests/test_railway_cron_restart_policy.py (an owner decision).
#
# Deliberately OUT: docs/architecture.md, although check_constants_documented
# reads it -- otherwise every docs commit would pay the full ~190s suite; CI's
# docs-check workflow covers it. .github/workflows/** -- no local test reads it.
_TESTED_CONFIG_FILES = (
    "pytest.ini", "requirements.txt", "requirements-dev.txt", "railway.cron.toml",
    "scripts/check_antipatterns.py", "scripts/antipattern_baseline.json",
    "scripts/check_constants_documented.py", "scripts/constants_doc_allowlist.txt",
)
# All of scripts/ (review 2026-10-13): tests import six more of them, two of
# which (backfill_vol_predictions, backfill_analyst_prices) run in the
# production maintenance cron lane. Small and rarely committed, so covering the
# directory is cheaper than keeping a per-file list in sync.
_TESTED_CONFIG_PREFIXES = ("scripts/",)
# The subset that defines the antipattern scan itself (what CI's
# antipatterns-check.yml path filter re-runs it on).
_SCANNER_CONFIG_FILES = ("scripts/check_antipatterns.py", "scripts/antipattern_baseline.json")


def _is_tested_path(path: str) -> bool:
    return (path in _TESTED_PATH_FILES or path in _TESTED_CONFIG_FILES
            or any(path.startswith(p) for p in _TESTED_PATH_PREFIXES + _TESTED_CONFIG_PREFIXES))


def _tested_paths_dirty(include_staged: bool = True) -> bool:
    """True when a file under a path the gates actually scan has an
    unstaged or untracked change right now -- i.e. the CURRENT working tree
    (what `pytest` actually runs against) no longer matches what a
    commit-time gate run verified, even when `HEAD^{tree}` (the INDEX at
    commit time) is unchanged. Without this check, "byte-identical tree"
    silently stood in for "byte-identical working tree", which are
    different claims whenever an uncommitted edit or a new untracked file
    exists (2026-10-02 review, Critical #2's second gap).

    `include_staged` controls whether a staged-but-uncommitted change also
    counts as "dirty" (default True -- the PUSH-time caller's need: a
    staged file under a tested path means the commit-time marker, if any,
    can't speak to it). The COMMIT-time caller passes `include_staged=False`
    (2026-10-02 review FIX-FIRST pass, Blocking 2a): staged changes are
    exactly what's about to be committed right now, so they are the
    EXPECTED difference from the pre-commit index, not extra dirt relative
    to what pytest, which just ran against the working tree, actually saw --
    counting them would make this permanently True for any real commit and
    defeat the marker entirely.

    `_git_names` already fails open to `[]` on any git error, matching this
    module's existing helpers' style (`_write_tree`/`_head_tree` do the
    same) -- a git-level failure here reads as "nothing dirty found," the
    same permissive default every other helper in this file already uses.
    """
    changed = (
        _git_names("diff", "--name-only")
        + _git_names("ls-files", "--others", "--exclude-standard")
    )
    if include_staged:
        changed += _git_names("diff", "--cached", "--name-only")
    return any(_is_tested_path(f) for f in changed)


def _git_names(*args: str) -> list[str]:
    try:
        r = subprocess.run(
            ["git", *args], capture_output=True, text=True, timeout=5,
            encoding="utf-8", errors="replace",
        )
        return r.stdout.strip().splitlines() if r.returncode == 0 else []
    except Exception:
        return []


def _get_staged_files(command: str = "") -> list[str]:
    """Files this commit will actually contain.

    `git commit -a` stages tracked modifications AS PART OF the commit, so at
    PreToolUse time `git diff --cached` is still empty -- which silently voided
    the review-citation, pytest and antipattern gates for any `-am` commit
    (2026-08-15 review finding; it compounded with `-am` not being recognised
    as `-m`). When -a/--all is present we union in tracked-but-unstaged files
    so the gates see the real contents. `--amend` likewise pulls in HEAD's own
    files, since the resulting commit carries them. A pathspec argument on the
    command itself (`git commit -m "..." <file>`) is unioned in too, since git
    commits it directly regardless of the index -- `git diff --cached` alone
    is blind to that case (2026-10-02 review, Medium #5 / bypass 1).

    Widened (2026-10-02 review FIX-FIRST pass, Blocking 4): a literal pathspec
    ARGUMENT only ever matched when it happened to BE an exact relative file
    path -- a DIRECTORY (`git commit -m x stock_analyzer`), `.`, a
    `./`-prefixed path, or a bulk list via `--pathspec-from-file=<file>` all
    bypassed the gate exactly as before that fix, since none of those equal
    the real changed file's own path string. Now we additionally ask GIT what
    a pathspec would actually touch (`git diff --name-only HEAD -- <pathspec>`),
    appended to -- never replacing -- the literal list below: `_git_names`
    already fails open to `[]` on any git error, so this can only ADD names,
    never silently drop the literal fallback. `--pathspec-from-file`'s VALUE
    is NOT threaded through to `git diff` as the same flag -- confirmed via a
    real invocation that `git diff` rejects `--pathspec-from-file` outright
    ("error: invalid option") even though `git commit`/`git add` accept it --
    so its named file's own LINES are read and fed in as regular pathspec
    arguments to the same `git diff -- <pathspec>` call instead.
    """
    staged = _git_names("diff", "--cached", "--name-only")
    tokens = _tokens(command)
    if _has_flag(tokens, "a", "--all"):
        staged += _git_names("diff", "--name-only")
    if "--amend" in tokens:
        staged += _git_names("show", "--pretty=", "--name-only", "HEAD")

    pathspecs = _pathspec_args(tokens)
    pfx_file = _pathspec_from_file_arg(tokens)
    if pfx_file:
        pathspecs = pathspecs + _read_pathspec_file(pfx_file)

    staged += pathspecs
    if pathspecs:
        staged += _git_names("diff", "--name-only", "HEAD", "--", *pathspecs)

    return sorted(set(staged))


# Files whose presence in a commit requires an Opus review citation (CLAUDE.md
# Hard Rule #4: constants, a gate, or a scoring/recommendation formula). This is
# the decision-engine core — a change to any of these can move a real buy/sell
# call, so the citation is required regardless of how small the diff looks (the
# 2026-08-04 Critical was a one-char boundary bug a design review had called
# harmless). Peripheral files that merely *display* or *consume* a score are
# intentionally NOT here — gating all of them would add friction without
# protecting a formula. Broadened 2026-08-04 from the original 5 to match Rule
# #4's written scope (was constants/risk_advisor/exit_advisor/daily_briefing/
# portfolio only; scoring formulas in scoring.py/pillars/ranking/targets were
# unguarded).
_GATE_FILES = {
    "stock_analyzer/constants.py",
    "stock_analyzer/risk_advisor.py",
    "stock_analyzer/exit_advisor.py",
    "stock_analyzer/daily_briefing.py",
    "stock_analyzer/portfolio.py",
    # scoring / recommendation formulas
    "stock_analyzer/scoring.py",        # composite assembly + weight application
    "stock_analyzer/valuation.py",      # valuation pillar
    "stock_analyzer/technicals.py",     # technical pillar
    "stock_analyzer/fundamentals.py",   # business-quality pillar
    "stock_analyzer/ranking.py",        # pick ranking/sort (Grow Today)
    "stock_analyzer/targets.py",        # price targets + R:R feeding ENTER_NOW
    "stock_analyzer/risk.py",           # portfolio risk metrics behind risk gates
    "stock_analyzer/bundle_loader.py",  # verdict assembly + availability gates
    "stock_analyzer/watchlist_advisor.py",  # emits REMOVE / ENTER_NOW verdicts
    # F-260 Phase 3 (added 2026-08-31): Home's risk/fragility/correlation
    # producer orchestration, extracted from app.py. More decision-bearing
    # than coord_freshness.py/outage_gate.py (deliberately NOT gated) --
    # this module SELECTS the offline sentinels a downstream gate (e.g.
    # Watchlist's ENTER_NOW beta check) keys on for safety.
    "stock_analyzer/home_risk_synthesis.py",
    # Daily new-position budget (added 2026-10-15): the pure decision that
    # caps the SUM of a day's new-position sizing across every surface.
    "stock_analyzer/daily_budget.py",
    "stock_analyzer/budget_view.py",
    # BuyWindowSplit 1a-ii (added 2026-12-04): the "Room held by ..." line -- what the
    # budget did to a card, in the owner's words (display only; never sizes).
    "stock_analyzer/budget_room.py",
    # BuyWindowSplit 1c (added 2026-12-05): what the one morning email tells the owner --
    # subject, inbox preview, Still Ready names, new-since tags, the dedup fingerprint.
    "stock_analyzer/morning_email.py",
    # R3 CostOnlySig (added 2026-12-05, docs/plans/r3-overnight-caches.md): the holdings term of
    # Home's Brief memo signature -- whether the memoised Brief still describes the book
    # (incl. Avg Cost), so a wrong signature serves a stale sell/trim card as current.
    "stock_analyzer/home_currency.py",
    # Added 2026-10-16 (docs/plans/shared-entry-check.md, chunk 2): the one
    # new-entry eligibility decision (stale / tone / macro / news / earnings)
    # that Grow Today and, from chunks 3-7, Watchlist/Analysis/email share.
    "stock_analyzer/entry_eligibility.py",
    "stock_analyzer/held_news_check.py",
    # Added 2026-10-30 (finding #22): the one pre-earnings analyst-rating-change flag
    # every surface shares; earnings_advisor sizes pre-earnings trims (was missing).
    "stock_analyzer/revision_flag.py",
    "stock_analyzer/earnings_advisor.py",
    # Added 2026-10-30 (finding #23): the one stop-vs-earnings-move decision the
    # Catalyst Watch Playbook (MONITOR, stop_at_risk) and the Brief trigger share.
    "stock_analyzer/earnings_stop_cover.py",
    # Added 2026-10-30 (finding #26 C1): the held-position trailing stop rule
    # (completed sessions only, only moves up) that C3 will make the stop every
    # breach / Act Today / cron protective email is judged against.
    "stock_analyzer/held_stop.py",
    # Added 2026-10-30 (finding #26 C3b): the driver that builds every holding's
    # held stop (history fetch, journal episode, fallback chain, manual-stop and
    # breach helpers) that the app, cron and headless engine all judge against.
    "stock_analyzer/held_stop_wiring.py",
    # Added 2026-11-16 (finding #26 C3c-1): the persisted held-stop floor (saved
    # full-history stop, its trade-and-policy fingerprint, the price-history
    # check and the EOD writer's rows) that keeps a fallback-frame stop from
    # falling below the last full-basis one; added while still unwired.
    "stock_analyzer/held_stop_floor.py",
    # Added 2026-11-16 (CpiYoyGap C1, docs/plans/cpi-yoy-gap-spec.md): date-keyed FRED
    # changes and the regime's CPI input (with its bounded fallback) that the
    # Rate-Cut Optimism hard gate reads; added while still unwired.
    "stock_analyzer/fred_periods.py",
    # Added 2026-11-18 (acted rule C2, docs/plans/acted-rule-and-report-periods.md):
    # the one shared rule for whether the owner acted on an entry call (window,
    # period cut-off, still open vs not acted, already_held exclusion) that the
    # weekly debrief and the monthly Decision Review read; added while still unwired.
    "stock_analyzer/entry_call_action.py",
    # Added 2026-11-18 (acted rule C3a, docs/plans/acted-rule-c3-spec.md): which
    # entry calls the weekly debrief lists as acted / not acted / still open /
    # carried over, its follow-through share, the recs lookback and the
    # Python-written bullets; added while still unwired.
    "stock_analyzer/debrief_entry_calls.py",
    # Added 2026-11-18 (acted rule C4a, docs/plans/acted-rule-c4-spec.md): which
    # entry calls the monthly Decision Review counts as bought / skipped / still
    # open / not judged, and which price grades the engine vs the owner's figures;
    # added while still unwired.
    "stock_analyzer/monthly_entry_calls.py",
    # Added 2026-10-30 (finding #13): whether a same-day macro release has passed,
    # i.e. whether the Brief macro card / Pre-Event Playbook still show a pre-release
    # hold / reduce instruction; imported by the gate file act_today_view.
    "stock_analyzer/macro_release.py",
    # Added 2026-11-10 (bug MacroSameDay): the static release dates, the sector impact
    # map and the FRED released flag that decide the G-07 macro entry hold
    # (entry_eligibility.macro_block_map) and the Brief's macro cards.
    "stock_analyzer/macro_calendar.py",
    "stock_analyzer/snapshot_context.py",
    # Added 2026-10-17 (docs/plans/headline-relevance.md): whether a headline counts
    # toward a ticker at all; applied once in bundle_loader before every news consumer.
    "stock_analyzer/news_relevance.py",
    # S-D 2026-10-19: the one sizing path
    "stock_analyzer/sizing_path.py",
    # Item C 2026-10-21: the provider-first price-target chooser that feeds the
    # Valuation pillar's PT Upside leg (decides which target scores, or none).
    "stock_analyzer/valuation_target.py",
    # LLM routing 2026-10-22 (docs/plans/llm-model-routing.md): the role -> model
    # registry and request builder; the score / filter / extract_trigger roles feed
    # the composite, Act Today/Review cards and the R-Multiple declared stop.
    "stock_analyzer/llm.py",
    # 2026-10-23: decides when the Diversification / Rebalancer redeploy headline may
    # call a candidate "a genuine entry" (composite AND R:R >= RR_ENTRY_MIN).
    "stock_analyzer/rr_readout.py",
    # 2026-10-23: the unrounded entry R:R measure + `clears` predicate G-32 uses to
    # hold Grow Today picks / adds below RR_ENTRY_MIN (nothing wired yet in C1).
    "stock_analyzer/entry_rr.py",
    # 2026-10-28: the R:R-pullback alert price shown on the Watchlist's "R:R below
    # 2:1" card; a user-facing decision-surface number from day one.
    "stock_analyzer/rr_pullback.py",
    # 2026-10-29: decides whether the redeploy headline may call an entry on today's
    # market tone; defers to Grow Today (owns buy calls).
    "stock_analyzer/entry_posture.py",
    # 2026-10-25: single source of trim share counts + the earnings-week overweight
    # trim rule shared by the Brief, Catalyst Watch playbook and Signals.
    "stock_analyzer/trim_sizing.py",
    # 2026-10-25: the App Settings model choice for fast / deep / extract; the
    # extract role reaches the Valuation pillar through analyst_coverage.
    "stock_analyzer/llm_settings.py",
    # 2026-10-26: validate_for_save is the fail-closed guard and payload_hash_for the
    # hash of a gated DB write (db.save_reference_table); validate_payload guards the
    # ticker rosters the scan and the Diversification Advisor read.
    "stock_analyzer/reference_data.py",
    # 2026-10-26: decides whether an AI model setting may be saved (Test-before-Save)
    # and what the App Settings Test role button sends.
    "stock_analyzer/ai_models_settings.py",
    # 2026-11-01: App Settings model choice for the decision roles (score /
    # filter / extract_trigger), the date-keyed score switch and its fallback.
    "stock_analyzer/llm_decision_settings.py",
    # 2026-11-01: the pass/fail eval that must pass before a decision role's
    # model may be saved.
    "stock_analyzer/llm_role_eval.py",
    # 2026-11-01: selects the eval sample and the current model it is compared with.
    "scripts/llm_role_eval.py",
    # 2026-11-01: the score cache's date key, which decides which model's
    # sentiment a given day's composite uses (the date-keyed score switch).
    "stock_analyzer/sentiment_cache.py",
    # 2026-11-01: decides what 🩺 System Trust says about the decision roles' model
    # in effect, a pending score switch and an unreadable / invalid settings row.
    "stock_analyzer/ai_models_view.py",
    # 2026-11-01 (owner U9): the news score prompt, the swing cap and the
    # suppress-only filter that hides or releases protective news cards.
    "stock_analyzer/news_intelligence.py",
    # 2026-11-01 (owner U9): extracts the Pre-Mortem trigger saved to trades as
    # the permanent R-Multiple declared stop.
    "stock_analyzer/premortem_monitor.py",
    # 2026-11-01 (owner U1-U4): refuses an AI Pre-Mortem price that isn't written
    # in the investor's commitment, before it is saved as the declared stop; also
    # defines "invented" in the model eval.
    "stock_analyzer/trigger_price_check.py",
    # 2026-11-06 (TJDup, docs/plans/trade-entry-guard.md D0): decides whether a new
    # trade entry looks like a duplicate of a journal row, and whether Confirm is
    # disabled or needs an explicit tick; a wrong call double-counts a fill.
    "stock_analyzer/trade_confirm.py",
    # DB-write / data-integrity + pipeline-trust (added 2026-08-15). CLAUDE.md's
    # review policy already listed "DB-write / data-integrity" as review-required,
    # but the hook didn't implement it -- so the Railway-cutover work (db.py,
    # cron_runner.py, system_health.py) went through a review only because it was
    # flagged by hand. Prose and hook now agree. Deliberately NOT extended to
    # every module that merely *calls* db: db.py is the write choke-point, and
    # gating consumers would add friction without protecting an invariant.
    "stock_analyzer/db.py",             # every persisted write goes through here
    "cron_runner.py",                   # unattended scheduled writer + email
    "stock_analyzer/system_health.py",  # the surface that proves the pipeline ran
    # Added 2026-09-12: three real data-integrity bugs in this one file in
    # 24 hours (373b267, c0d03ae, 2295b95 -- cross-path income-event
    # dedup), each a genuine root cause, not a variant of the same bug.
    # Classifies/dedupes every SnapTrade transaction before it reaches
    # db.py's writers -- squarely "DB-write / data-integrity" per CLAUDE.md's
    # prose policy, which the mechanical list had never actually caught.
    "stock_analyzer/broker_sync.py",
    # Added 2026-11-07 (TJDate C4): the CSV-import dedup (classify_against_existing)
    # decides which statement lines are written as new trades -- a DB-write /
    # data-integrity path, same class as broker_sync.
    "stock_analyzer/broker_import.py",
    # Added 2026-11-07 (N1 C7): the pure planner for which per-ticker
    # daily_snapshots rows a repaired account row's book implies (upsert / delete /
    # refuse) -- a DB-write / data-integrity path, the Today's-P&L baseline.
    "stock_analyzer/snapshot_row_repair.py",
    # Added 2026-11-09 (N1-LogTime): the pure evidence rule that decides whether
    # owner-named trades explain a legacy account row's gross_book gap to the
    # cent, and so what `account_snapshot_backfill.py --explain` writes -- a
    # DB-write / data-integrity path, same class as account_snapshot_repair.
    "stock_analyzer/explained_gap_repair.py",
    # Added 2026-11-09 (TJDate C1): the pure log-time checks for a hand-entered
    # trade -- default date, fill-time requirement, the stored traded_at, the
    # NON_TRADING_DATE / OUTSIDE_RTH / FUTURE and price-band findings, and the
    # match against unlinked Robinhood fills -- which decide what the Trade
    # Journal form blocks, ticks or switches to the broker-prefill path; a wrong
    # call stores a wrong date, time or price in the journal that sizes every sell.
    "stock_analyzer/trade_entry_checks.py",
    # Added 2026-11-10 (TJDate C5): the pure journal-vs-Robinhood matcher -- one
    # verdict per unlinked journal row and per broker fill (link / combined fills /
    # re-dated / wrong price or quantity / not in the journal / not in Robinhood),
    # the "not compared yet" lag rule and the one-click eligibility pre-filter that
    # the Phase-2 correction planner and the Home / Pending Imports lines read; a
    # wrong verdict tells the owner a real trade is missing or a correct row is wrong.
    "stock_analyzer/journal_broker_match.py",
    # Added 2026-11-12 (TJDate U9a): the pure verdicts of Pending Imports -- one
    # verdict per pending Robinhood fill (already in the journal / differs / not in
    # the journal / unclear / not compared) and the decision of which of "Log This
    # Trade" and "Already logged" is disabled or needs a tick; a wrong call lets a
    # fill be logged twice or dismissed while it is missing from the journal.
    "stock_analyzer/pending_import_verdict.py",
    # Added 2026-11-12 (TJDate U8a): the pure view of the journal-vs-Robinhood
    # comparison -- which differences the Home line counts and at which tier
    # (warning only when share counts change), which it leaves to the broker-drift
    # notice, how 💰 Account groups them, and when "Log This Trade" is offered for a
    # fill that is in no journal row; a wrong call hides a missing trade or lets a
    # fill be logged twice.
    "stock_analyzer/journal_match_view.py",
    # Added 2026-11-13 (RecTime C1, docs/plans/fill-time-typed.md): the one
    # comparison of a trade's stored time with a broker sync's completion time
    # (after / before / can't tell, by how the time was recorded); Capital vs
    # Margin, the budget basis and the broker-drift excuse read it from C3/C4, so
    # a wrong call counts a trade a second time against the anchor or the budget.
    "stock_analyzer/sync_timing.py",
    # Added 2026-11-13 (RecTime C3, docs/plans/fill-time-typed.md): Capital vs
    # Margin's cash reconstruction and its self-check (`validate_reconstruction` /
    # `render_gate`) that withholds the margin verdicts when the rebuilt cash drifts
    # from the recorded cash; its late-trade anchor decides which same-day trades
    # are folded into the anchor, so a wrong call fails the self-check or hides a
    # real drift.
    "stock_analyzer/capital_vs_margin.py",
    # Added 2026-11-14 (U7 / net-capital-broker-frame C1, docs/plans/net-capital-broker-frame.md):
    # the pure check of net capital and the daily-budget basis against Robinhood's own
    # positions; once wired (C3 / C4) it lowers the F-255 sizing cap and the F-306 budget
    # basis, so a wrong pairing, share diff or tightening rule mis-sizes every new buy.
    "stock_analyzer/broker_frame.py",
    # Added 2026-11-14 (U7 C3 / C4, docs/plans/net-capital-broker-frame-c3-spec.md):
    # the one builder of the sizing capital inputs; F-255's net capital and the F-306
    # budget basis are the lower of the journal figure and Robinhood's positions, and
    # the budget must be fed the RAW journal net (never the reconciled one: a BUY
    # logged after the sync would be subtracted twice), so a wrong input here
    # mis-sizes every new buy in the app and in the emails.
    "stock_analyzer/effective_capital.py",
    # Added 2026-11-15 (account scorecard C1, docs/plans/account-scorecard.md): the
    # figure the owner reads before adding capital; its anchor / flow-window / end-row
    # rules are data-integrity rules built on account.py, account_row_trust.py and
    # period_inputs.py.
    "stock_analyzer/scorecard.py",
    "stock_analyzer/scorecard_inputs.py",
    # Added 2026-09-15 (beta-repair Phase 2): the beta card's lever
    # arithmetic (trim/swap/add dollar targets, relief-per-dollar ranking,
    # margin/leverage side-effect) -- a recommendation-formula module per
    # CLAUDE.md's prose policy from day one, gated mechanically now rather
    # than relying on whoever edits it next to remember the prose rule
    # (the exact gap CLAUDE.md's own "Review & test economy" section warns
    # against -- two 2026-07-15 commits shipped without a required citation
    # for precisely this reason).
    "stock_analyzer/beta_repair.py",
    # Added 2026-10-02 (review M6): CLAUDE.md's own "Review REQUIRED" prose
    # already covers these three -- a scoring/recommendation formula, a
    # hard-gate feeder, and the module deciding what gets emailed as a BUY/
    # protective call -- but the mechanical list had never caught up, so
    # enforcement was honor-system only (every real commit touching them
    # this window got a voluntary review anyway; nothing slipped through
    # yet, per the audit's own note -- this closes the gap before it does).
    "stock_analyzer/etf_scoring.py",          # the ETF composite formula
    "stock_analyzer/sector_fit.py",           # feeds the hard SECTOR_CEILING gate (app + cron)
    "stock_analyzer/headless_alert_engine.py",  # decides the emailed BUY/protective lists
    # Added 2026-10-04 (ETF Phase 2b, docs/plans/etf-multi-asset-support.md
    # "Phase 2b" section): decides whether an ETF becomes a NEW Grow Today
    # buy candidate at all -- the macro/AUM/held-group/composite-bar
    # eligibility gate plus the TRAP-B-safe shadow-composite resolution --
    # a decision surface from day one, same posture as etf_scoring.py.
    "stock_analyzer/etf_candidates.py",
    # Added 2026-10-15 (technical-pillar withhold, C2): the one function every
    # decision consumer asks "can this bundle back a verdict?" -- a change here
    # moves buy/withhold calls across portfolio, briefing, watchlist, ETF lanes.
    "stock_analyzer/pillar_availability.py",
    # Added 2026-10-06 (G-25, docs/plans/cluster-add-gate.md): decides which
    # held tickers get their Grow Today "add-to-winner" suggestion suppressed
    # when a new correlation cluster forms -- a cross-feature coordination
    # surface (a Home/Intelligence-produced signal gating a Grow Today
    # recommendation), same posture as etf_candidates.py from day one.
    "stock_analyzer/cluster_add_gate.py",
    # Added 2026-10-08 (G-26, owner decisions ratified same day): decides
    # which held tickers get their Grow Today "add-to-winner" suggestion
    # paused for a STANDING danger-tier correlated pair, independent of
    # whether a PAIR_RISK trim card exists for it -- same cross-feature
    # coordination posture as cluster_add_gate.py, checked BEFORE it in both
    # _grow_today and _buy_candidates.
    "stock_analyzer/pair_add_gate.py",
    # Added 2026-10-06 (owner-approved, same treatment as etf_candidates.py):
    # the single source of truth for "how many Act Today items are there right
    # now" across every render surface (Home's badge/chip/section headers,
    # Summary's pill/chips) -- a decision surface from day one (what counts as
    # an active vs. demoted/resolved item, and the offline-vs-clear
    # distinction that prevents a crashed Brief build from reading as a false
    # all-clear).
    "stock_analyzer/act_today_view.py",
    # Added 2026-11-19 (dock C1b, owner decision): decides what the bottom dock
    # tells the user about Act Today on every page but Home -- the count, the
    # offline-vs-clear distinction (an unchecked Brief never reads as a calm
    # all-clear) and the "may be out of date" caveat on a stale or earlier-day
    # digest. A decision surface from day one, same posture as act_today_view.py.
    "stock_analyzer/home_dock_digest.py",
    # Added 2026-11-21 (#34c C1, docs/plans/broker-connection-alarm-34c.md): decides
    # whether the broker checks are caveated as possibly stale and, from C2, when the
    # connection alarm emails; a wrong call hides a dead Robinhood connection or cries
    # wolf. Added while it only records (C1), so the later decision logic is gated.
    "stock_analyzer/broker_connection.py",
    # Added 2026-11-21 (market and sector trend C1, docs/plans/market-sector-trend.md):
    # decides the Rising / Weakening / Falling / Steady label shown for each index
    # and sector fund (and the correction / bear-market words); a wrong call tells
    # the owner a falling market is fine, or contradicts Market-Risk Posture.
    # Display only today; gated from the start so a later rule edit gets review.
    "stock_analyzer/market_trend.py",
    # Added 2026-11-22 (EnterNowInProtect C1, docs/plans/entry-regime-check.md):
    # decides the hold / clear / unknown verdict of the pre-registered entry regime
    # rules A / B / C and the daily shadow row; a wrong call mis-measures (and at
    # go-live would mis-gate) new entries. Measure-only while unwired; gated from
    # the start so a later rule edit gets review.
    "stock_analyzer/entry_regime.py",
    # Added 2026-11-22 (EnterNowInProtect C2, docs/plans/entry-regime-check.md):
    # holds go_live_check, the pre-registered go-live test for the entry regime
    # hold; an unreviewed edit could change the test before the read. Read-only
    # diagnostic; gated so the criteria cannot drift unreviewed.
    "stock_analyzer/enter_now_readout.py",
    # Added 2026-11-24 (StopUnavailableNoEntry, docs/plans/stop-unavailable-holdings.md):
    # decides what a holding with no automatic stop yet (a new listing) is told, on
    # Home, in the composite-withheld notice and in the pre-market email, and
    # validates the stop the owner types before it is written; a wrong call tells
    # the owner a stop protects a name that has none, or writes a stop that fires
    # at once.
    "stock_analyzer/young_holding_stop.py",
    # Added 2026-11-24 (EW C1, docs/plans/earnings-week-trim-consistency.md):
    # decides which Brief sell "names" a held ticker and so which standing surface
    # (Tune-up, Risk Analysis, Rebalancer) defers its own trim to it; a wrong call
    # hides a real sell behind another surface's call (a `risk` attribution card
    # is not a sell of its ticker) or leaves two sell sizes for one name.
    "stock_analyzer/held_trim_owner.py",
    # Added 2026-11-24 (EW C4): sizes sells -- the Rebalancer's trim share counts;
    # a wrong call sells the wrong size or a second time beside an Act Today sell.
    "stock_analyzer/rebalancer.py",
    # Added 2026-11-24 (U6, docs/plans/brief-one-trim-per-name-u6.md): merges the
    # Brief Review list's same-name Act trims into ONE (the largest sale by shares)
    # and demotes the rest to non-trade cards; a wrong call sells less than a card
    # said to, or leaves two sell sizes for one name.
    "stock_analyzer/brief_trim_merge.py",
    # Added 2026-11-25 (U6b C1, docs/plans/signals-catalyst-act-trim-mention-u6b.md):
    # decides when 📡 Signals / 🔔 Catalyst Watch say a held name has an Act Today
    # sell, and the Signals all-clear headline; a wrong call hides a sell or names
    # one that isn't there.
    "stock_analyzer/act_sell_mention.py",
    # Added 2026-11-25 (entry-fail-closed C1, docs/plans/entry-fail-closed.md):
    # decides whether a buy check actually ran (earnings read: n/a / date / no
    # date / failed; later fit, beta and tone); a wrong state lets a buy through
    # on a check that never ran, or holds one that did.
    "stock_analyzer/buy_check_state.py",
    # Added 2026-11-25 (SlidingStop C1, docs/plans/sliding-stop.md): the carried
    # held stop for partial / prior-close stops (apply, write, sweep, notice tier);
    # a wrong call lets a stop slide down with the price, or carries one into a
    # different position.
    "stock_analyzer/held_stop_carry.py",
    # Added 2026-11-26 (SlidingStop C3, docs/plans/sliding-stop-c3-spec.md): whether
    # the EOD carry writer may trust the session closes its seed guard reads (a
    # forced run before the close passes none); a wrong call seeds a carried stop
    # from a half-finished bar.
    "stock_analyzer/eod_session_closes.py",
    # Added 2026-11-26 (SlidingStop C4, docs/plans/sliding-stop-c4-spec.md): which
    # holdings the Home / premarket "Stop basis" notice names (a journal fault leaves
    # a prior-close stop) and whether it reads error, warning or info; a wrong call
    # stays silent on a stop that slides down with the price, or says it is held when
    # it is not.
    "stock_analyzer/stop_basis_notice.py",
    # Added 2026-11-26 (entry-fail-closed C2b, docs/plans/entry-fail-closed-c2b-spec.md):
    # where the 📋 Watchlist's sector / beta fit frame comes from (Home's, a page
    # self-build, or flat) and the banner / beta note that disclose it; a wrong call
    # reads a frame Home didn't build as fit-checked, or stays silent on a held name.
    "stock_analyzer/watchlist_fit_source.py",
    # Added 2026-11-26 (DeferSizeBlind C1, docs/plans/defer-size-blind.md): how many
    # shares today's Act Today call commits to selling per name (exit / fewest shares /
    # unknown) and whether that sell covers a Tune-up / Risk Analysis / Rebalancer trim
    # (covered / partial / unknown); a wrong call hides a ceiling trim behind a smaller
    # Act sell, or shows a second sale beside a covering one.
    "stock_analyzer/act_sell_cover.py",
    # Added 2026-11-26 (BriefBreachRestore A-C1, docs/plans/brief-breach-restore-batch1-spec.md):
    # what a recovered stop breach restores: the per-name Act / Review cards the breach
    # suppressed at build, read only by act_today_view for a ticker whose breach it
    # demoted; a wrong call shows no sell on a recovered deterioration-exit name, or two
    # sells on one name.
    "stock_analyzer/breach_recovery.py",
    # Added 2026-11-26 (BriefSkipSizeBlind B-C1, docs/plans/brief-skip-size-blind-b1b2-spec.md):
    # folds a larger same-name Review trim (profit-lock, earnings-week, weak-large, the
    # deterioration floor under a Sell) into the Act Today card's min_trim; a wrong call
    # sells less than a rule asked, or shows two sells on one name.
    "stock_analyzer/act_trim_fold.py",
    # Added 2026-11-26 (BriefSkipSizeBlind B-C3, docs/plans/brief-skip-size-blind-b3-spec.md):
    # settles the Tune-up beta / Sharpe trim cards against the live Act Today sell sizes;
    # a wrong call hides a beta trim behind a smaller sell or shows a second sale beside
    # a covering one.
    "stock_analyzer/tuneup_cover.py",
    # Added 2026-12-06 (R4 C2, docs/plans/r4-sell-cards.md): settles the Tune-up beta card
    # against the single-name ceiling card on the same name (the larger valid size keeps its
    # card, a tie keeps the ceiling card) and writes the Risk Analysis beta line; a wrong
    # call shows two sell asks of different sizes on one holding or hides the larger one.
    "stock_analyzer/standing_trim_settle.py",
    # Added 2026-12-06 (R4 C3, docs/plans/r4-sell-cards.md): folds a risk-off trim that a
    # same-name Act Today sale already covers into that sale as a rider, in the view every
    # count surface reads; a wrong call hides a risk-off trim that is not covered, or counts
    # one name as two cards.
    "stock_analyzer/act_name_collapse.py",
    # Added 2026-12-08 (ThesisLaneKilledByDeploy): decides whether a cron run of a weekly
    # lane counts as a run (writes a heartbeat and a healthchecks ping); a wrong call lets an
    # off-day manual run hide a missed or killed Sunday / Saturday run on both monitors.
    "stock_analyzer/cron_fire_day.py",
    "stock_analyzer/stop_breach_timing.py",
    # Added 2026-12-09 (BreachTimingMemoAfterClose): re-words a memoized stop-breach card and
    # Signals alert at the render clock; a wrong call shows "sell now" after the close (an
    # extended-hours sale) or delays a real sale.
    "stock_analyzer/breach_retime.py",
    # Added 2026-12-09 (R5 C4, SplitDetectorTwoPaths): the split decision withholds deterioration calls and offers Apply.
    "stock_analyzer/split_detector.py",
    # Added 2026-12-14 (B3 C1, SplitBrokerAdjusted + SplitRowRedated): reads an applied split by
    # ratio, not by SPLIT-row date, and guards Apply; a wrong call re-flags an applied split (a
    # second halving) or hides a real one behind a false "already applied".
    "stock_analyzer/split_basis.py",
    # Added 2026-12-14 (B2 C1, docs/plans/b2-brief-news-pass.md): the sentences on a held name's
    # critical-news Act card (the stop in force, the hidden deterioration Watch's escalation, the
    # pre-mortem hand-off) and the headline folded onto a deterioration Watch; a wrong call tells
    # the user to tighten a stop that is already at the price, hides a TRIM trigger, or reads
    # "hold" beside a fired exit commitment.
    "stock_analyzer/news_card_text.py",
    # Added 2026-12-14 (B2 C2, MacroAff leg 2): the "Affected" wording on the macro cards and its
    # re-read when a stop breach that counted as a sale at build recovers live (the pre-event
    # trim's "Not T: ... sells all of it", the all-covered Watch); a wrong call keeps telling the
    # user a recovered name is being sold, or re-lists a name that is still sold.
    "stock_analyzer/macro_affected.py",
    # Added 2026-12-14 (B2 C2, BetaTrimNearBookNoop): writes the rec_events `beta_trim` history row,
    # which the signal-calibration readers score; it now shares the beta card's one pick
    # (`beta_trim_size.pick`) and its no-change guard, so a wrong call records a trim the card
    # never asked for, or none where it did.
    "stock_analyzer/rec_events_capture.py",
    # Added 2026-12-10 (R5 C9, ManualStopSplit): re-reads a manual stop set before a stock split
    # in today's share prices on every surface; a wrong call shows a false breach (a pre-split
    # stop twice too high) or cuts a stop that was typed after the split.
    "stock_analyzer/manual_stop_split.py",
    # Added 2026-12-10 (R6 C3, RecEventsBetaTrimFraction): the beta-trim sizing (to-target vs the
    # per-name cap, whole shares, predicted beta) shared by the live 🔧 beta card and its rec_events
    # history row; a wrong call sizes the sale wrong on the card or records a sale the card never asked for.
    "stock_analyzer/beta_trim_size.py",
    # Added 2026-12-10 (R6 C1, ExitSignalsCachedPrice): strips the price-derived fields from an
    # exit_signals history row built from a saved price copy; a wrong call lets a stale price anchor
    # the protective track record, or blanks the signal / score the protective readers still need.
    "stock_analyzer/exit_signal_capture.py",
    # Added 2026-12-12 (R7 C1, AtRiskBriefSilent): the one at-risk stop band (0 < gap <=
    # POSITION_AT_RISK_GAP_PCT) shared by the Brief, Signals, the sector card and the lifecycle, and
    # the Awareness item for a near-stop name whose stop needs no change; a wrong call hides a name
    # sitting just above its stop, or flips Home's banner to "Action Required" at the wrong gap.
    "stock_analyzer/stop_proximity.py",
    # Added 2026-12-12 (R7 C2, EodSavedCopyWriters leg 5): decides when the EOD pullback email's
    # "~N%" book line carries a "measured on N of M holdings" / approximate caveat; a wrong call
    # presents a partly measured figure as the whole book, or misstates what it was measured on.
    "stock_analyzer/pullback_book.py",
    # Added 2026-12-12 (R7 C3, RiskNoPriceShare + UnpricedBookBeta G-06 leg): the cost-estimated
    # weight of holdings that couldn't be priced, the one over-cap predicate shared by the risk
    # disclosure and the G-06 buy gate (beta_fit masks the book beta when it binds); a wrong call
    # lets a high-beta buy through on a partly priced book, or holds buys on a fully priced one.
    "stock_analyzer/unpriced_share.py",
    # Added 2026-12-12 (R7 C6, DebriefEnterNow cause 3): decides which of the week's trades no
    # app call stands behind for the weekly Debrief (a buy with no entry call or add card on or
    # before it; a sale with no protective signal or trim / concentration card in the window;
    # owner-tagged trades never named); a wrong call tells the owner a followed signal was
    # "unprompted", or calls an unchecked sale clean.
    "stock_analyzer/debrief_unprompted.py",
    # Added 2026-12-12 (R7 C6, with C7 readers to follow): the one reading of a trade's
    # followed_signal field (yes / no / discretionary / blank); debrief_unprompted uses it to skip
    # a trade the owner tagged as app-prompted; a wrong reading names a followed trade as
    # unprompted, or hides an unprompted one.
    "stock_analyzer/followed_signal.py",
    # Added 2026-12-12 (R7 C7, SellTriggerAutofill): what the Trade Journal's "Signal at time of
    # trade" holds on a SELL (the active sell trigger for the name, today only, from a fresh
    # _reduce_calls) and which prefill texts survive the save (only on a SELL dated today); a
    # wrong call writes a stale or opposite signal into trades.signal_seen, a history field the
    # E3 audit and the Track Record read.
    "stock_analyzer/sell_trigger_prefill.py",
    "stock_analyzer/split_row_notice.py",
    "stock_analyzer/fill_session.py",
    "stock_analyzer/broker_orders.py",
    # Added 2026-11-26 (beta gate C1, docs/plans/beta-gate-c1-spec.md): the one G-06
    # portfolio-beta predicate and its couldn't-check decision, shared by the Watchlist
    # and (from C2) Grow Today and the cron emails; a wrong call lets a high-beta buy
    # onto a high-beta book, or holds one that fits.
    "stock_analyzer/beta_fit_gate.py",
    # Added 2026-11-26 (beta gate C3, docs/plans/beta-gate-c3-spec.md): the one rule
    # for whether the saved market scan may size today's new picks (only a scan taken
    # at or after today's 09:30 ET open); a wrong call sizes picks off another
    # session's prices, or hides fresh ones.
    "stock_analyzer/scan_freshness.py",
    # Added 2026-11-26 (beta gate C4, docs/plans/beta-gate-c4-spec.md): the 11:30
    # pullback-entry decision: which morning go picks are emailed as an entry window
    # (the dip trigger, the SPY guard and, from G-35, the pick's own stop); a wrong
    # call emails a buy on a name already below the stop its own pick set.
    "stock_analyzer/intraday_entry.py",
    # Added 2026-11-27 (buy-check C4a, docs/plans/entry-fail-closed-c4-spec.md): when
    # 🏠 Home's market-tone read may be reused by another page (under
    # TONE_HOME_READ_MAX_AGE_MINUTES and the same session) and the wording of a read
    # that couldn't be made; a wrong call lets a page call an entry off a stale or
    # unreadable market, or holds one that is fine.
    "stock_analyzer/tone_freshness.py",
    # Added 2026-11-27 (buy-check C4m, docs/plans/entry-fail-closed-c4m-spec.md):
    # what an unreadable macro-event calendar means for a new buy (a whole-day Grow
    # Today hold, a per-name Watchlist / Analysis / email hold, the cron failure
    # line); a wrong call reads "couldn't read the calendar" as "no event due" and
    # calls a buy into a CPI / jobs / Fed release, or holds every buy on a good day.
    "stock_analyzer/macro_read.py",
    # Added 2026-11-28 (SoldTodayLeak, buy-check C5 chunk B,
    # docs/plans/entry-fail-closed-c5-spec.md section 4): what an unreadable trade
    # journal means for a new buy (a per-name Watchlist / Analysis / email hold, a
    # whole-day Grow Today hold, the cron failure line) and the "you sold X today"
    # Analysis hold; a wrong call reads "couldn't read the journal" as "nothing sold
    # today" and suggests buying back a name sold this morning, or holds every buy.
    "stock_analyzer/journal_read.py",
    # Added 2026-11-30 (entry-holds Batch A1, docs/plans/entry-holds-batch-a.md A1-2):
    # when the S&P 500 trend label (Weakening / Falling at the last completed close, rule A
    # of the entry-regime check) holds every new entry -- the per-name hold, Grow Today's
    # final pass that moves the would-be picks / adds into the G-37g buckets, the banner,
    # the failure line and the memo signature; a wrong call lets a buy through into a
    # falling market, holds every buy on a good day, or reads an unreadable trend as clear.
    "stock_analyzer/trend_hold.py",
    # Added 2026-11-30 (entry-holds Batch A1, A1-6): when an unbuildable G-26 / G-25
    # correlation map holds an add-to-winner (only when the caller says the maps were
    # wired); a wrong call lets an add through with its correlation pauses never run (the
    # old D4 fail-open), or holds every cron add whose maps were never built.
    "stock_analyzer/corr_add_unread.py",
    # Added 2026-11-27 (buy-check C5 chunk A, docs/plans/entry-fail-closed-c5-spec.md):
    # when a partly priced book holds a new buy (an unpriced holding's sector, or every
    # classified sector when its sector can't be named) and the wording every surface
    # shows; a wrong call lets a buy through into a sector whose weight reads low
    # because a holding couldn't be priced, or holds buys in sectors it can't affect.
    "stock_analyzer/sector_unpriced.py",
    # Added 2026-11-27 (brief-consolidation C1, docs/plans/brief-consolidation-spec.md
    # Q9): what counts as a reduce call on a name (Act-lane reduce kinds + Review trim
    # types), which cards the news fold drops and annotates, and the Act / Aware bucket
    # split; a wrong call hides a real sell behind a "hold" card or drops a risk flag.
    "stock_analyzer/decision_bucket.py",
    # Added 2026-11-27 (brief-consolidation C3, docs/plans/brief-consolidation-spec.md
    # row MacroTrimDefer): which affected holding the macro pre-event trim lands on
    # (passed over only when today's Act Today call sells at least as much of it) and
    # how many shares it sells; a wrong call trims the wrong name, stacks a second sale
    # on a name already being sold, or drops the pre-event trim with no line saying why.
    "stock_analyzer/macro_trim_target.py",
    # Added 2026-11-27 (brief-consolidation C2, docs/plans/brief-consolidation-spec.md
    # row RiskOffTrimShift): which names the risk-off de-risk skips (only a name whose
    # whole position is already sold: stop breach, deterioration EXIT; the one rule for
    # Home, the 08:00 email and the forward simulator) and how a kept risk-off trim is
    # reconciled with the same name's other sells and Watch; a wrong call moves the trim
    # off the real top-beta name, stacks a second sale on a name already being sold, or
    # leaves a Watch contradicting the trim.
    "stock_analyzer/risk_off_pool.py",
    # Added 2026-11-27 (brief-consolidation C1b, docs/plans/brief-consolidation-spec.md
    # section 1b, row SectorCapCardMerged): when a sector Hard Cap card counts a same-name
    # exit / Sell toward its own trim (a member sold in full is netted out of the target,
    # a partial seller is only named) and the line the card shows; a wrong call shrinks
    # the sector trim for a sale that isn't a full exit, or leaves the user selling the
    # same shares twice.
    "stock_analyzer/sector_cap_cover.py",
    # Added 2026-11-28 (SectorTrimCashDenom, docs/plans/sector-trim-cash-basis.md, owner
    # decision: cash basis for the whole sector card): how much of an over-cap sector the
    # Hard Cap card sells so the sector reaches SECTOR_ELEVATED even if the proceeds stay
    # as cash; a wrong call under-trims a sector over the cap or sells far too much.
    "stock_analyzer/sector_trim_size.py",
    # Added 2026-11-28 (protective-email Batch 1, docs/plans/protective-email-batch1-spec.md,
    # owner ruling 1): whether the 8am protective email is sent again (an open stop breach /
    # EXIT / risk-off trim is re-sent every trading day and when it grows, never dropped on
    # an unreadable state), the stop-breach directive's live re-check wording, and which
    # items the 09:45 "handle exits first" box lists; a wrong call goes silent on an
    # unacted stop breach or shows a recovered breach as an exit.
    "stock_analyzer/protective_resend.py",
    # Added 2026-11-29 (sell-cards Batch 3, docs/plans/sell-cards-batch3.md, owner ruling 7):
    # which Act Today card owns a name that is sold (stop breach > deterioration EXIT > Sell
    # > TRIM), the Sell reason that rides on an EXIT card, and whether a deterioration peak
    # fell back to the last 63 sessions (the caveat on the card); a wrong call shows the
    # weaker card for a full exit or hides that the peak may pre-date the buy.
    "stock_analyzer/sell_card_owner.py",
    # Added 2026-11-29 (sell-cards Batch 3, SellSizeJournalShares / BrokerOnlyUnprotected):
    # reads the broker-drift verdict into the dated "Robinhood showed N shares" line on a
    # sell card and the Robinhood-only (unprotected) positions; a wrong call prints a
    # misleading count beside a sell, mixes the broker count into a size, or reads an
    # unchecked snapshot as a match.
    "stock_analyzer/broker_qty_check.py",
    # Added 2026-11-29 (Batch 4, docs/plans/redeploy-buy-check-batch4.md): the one buy
    # check on the redeploy headlines (beta, unpriced sector, news, macro, earnings,
    # sold today, Grow Today's own hold); a wrong call lets the Rebalance plan or the
    # Signals ADD list call an entry Grow Today and the Watchlist would hold.
    "stock_analyzer/redeploy_buy_check.py",
    # Added 2026-11-29 (Batch 4b, docs/plans/analysis-sizes-held-4b-spec.md, owner Batch 4 Q1):
    # which not-held Buy on 📈 Analysis loses its share count to the Watchlist's own
    # portfolio-fit holds (sector cap, unknown / unpriced sector, G-06 beta, fit or beta
    # couldn't be checked); a wrong call prints a size beside a breached cap or beta, or
    # withholds a size the Watchlist would allow.
    "stock_analyzer/analysis_fit_hold.py",
    # Added 2026-11-29 (readout-definitions Batch 2 Opus review, suggestion 6): the gate id a
    # Gate Suppression Ledger row is written under (G-06 vs G-06g) and how the ledger is
    # graded (close-anchored alpha, one alpha per episode); the pre-registered ledger look
    # and the gate retirement review read these, so a wrong call mis-grades a gate.
    "stock_analyzer/gate_ledger.py",
    "stock_analyzer/gate_ledger_readout.py",
    # Added 2026-11-25 (RiskListwiseYoung C1, docs/plans/risk-young-holding.md):
    # which holdings count in the book's risk series and when portfolio risk reads
    # unknown; a wrong call understates the book's beta / VaR or shrinks the window
    # to a new holding's few days.
    "stock_analyzer/risk_window.py",
    # Added 2026-11-25 (CorrYoung C1, docs/plans/corr-young-holding.md): which
    # holdings the correlation matrix measures (>= CORR_MIN_OBS_TRUSTED returns,
    # each pair on its own shared days) and the sample size every correlation gate
    # compares to the floor; a wrong call reads chance pairs as "moving together"
    # or hides a real one.
    "stock_analyzer/corr_window.py",
    # Added 2026-11-25 (RiskListwiseYoung C4, docs/plans/risk-off-unchecked-c4-spec.md):
    # decides when the risk-off de-risk check "couldn't run" (portfolio beta unmeasured
    # while the market regime is armed) and words the Home / pre-market disclosure; a
    # wrong call stays silent on a skipped protective check or warns when it ran.
    "stock_analyzer/risk_off_check.py",
    # Added 2026-11-27 (sell-check-unread C1, docs/plans/sell-check-unread-3a-3b.md):
    # the per-leg risk-off regime read (tripped / clear / unread); decides "partly
    # read" vs calm for every regime display and the de-risk unchecked check; a wrong
    # call shows an unread regime as calm, or changes when a de-risk trim arms.
    "stock_analyzer/regime_read.py",
    # Added 2026-11-27 (sell-check-unread C3, docs/plans/sell-check-unread-3a-3b.md):
    # which held names / checks the cron protective and EOD lanes did not really check
    # (unpriced, cached, behind, depth-only, raised) and the lane failures they cause;
    # a wrong call lets an unchecked holding read as a clean morning.
    "stock_analyzer/protective_coverage.py",
    # Added 2026-11-27 (buy-check C3a, docs/plans/entry-fail-closed-c3-spec.md):
    # resolves a name's next earnings date ONCE from Yahoo and the FMP calendar (a past
    # date is never the next report; the earliest future date wins; a report with an
    # actual EPS passes; a Yahoo date within EARNINGS_PAST_DATE_HOLD_DAYS with nothing
    # confirming a next one reads failed); every earnings gate, trim and card reads it.
    # A wrong call hides a real report ahead of a buy or a trim, or holds a name that is clear.
    "stock_analyzer/earnings_date.py",
    # Added 2026-11-27 (buy-check C3a): the FMP earnings-calendar cross-check behind that
    # resolution (two calls, a whole-index failure, per-ET-day cache, reported only with
    # an actual EPS); a wrong call turns an unreadable calendar into "nothing due", or
    # passes a phantom report.
    "stock_analyzer/earnings_xcheck.py",
    # Added 2026-11-30 (ReallocateUnsized, docs/plans/2026-11-30-fix-specs.md §3): decides which Grow Today names the 🏠 Act Today weak-large trim card names as a reallocation target (sized today and entry R:R at or above RR_ENTRY_MIN); a wrong call names a buy the app won't size or that fails the 2:1 bar.
    "stock_analyzer/realloc_targets.py",
    # Added 2026-11-30 (GrowRrUndisclosed (b), docs/plans/2026-11-30-fix-specs.md §8; Opus
    # review): decides against RR_ENTRY_MIN whether a 🏠 Grow Today buy card says its entry
    # R:R is below the 2:1 bar, and feeds tone_freshness.grow_header_view's header line; a
    # wrong call hides a poor-R:R warning on a buy or puts one on a good entry.
    "stock_analyzer/grow_rr_note.py",
    # Added 2026-12-01 (round (b) C1, docs/plans/grow-not-buying-day.md section 1.1): the ONE
    # definition of pre-open / open / after-close / closed-day (open from SESSION_OPEN, close
    # from trade_entry_checks.session_hours) that Grow Today's after-close hold
    # (tone_freshness._not_today_hold) agrees with, and when a Home Brief built in one phase
    # is rebuilt in the next; a wrong call lets Grow Today call entries after the close, or
    # holds them during the session.
    "stock_analyzer/session_phase.py",
    # Added 2026-12-01 (round (b) C2, docs/plans/grow-not-buying-day.md section 1.1 / 1.3 /
    # 1.7): the statement layer over the post-budget Grow Today: whether the header, the New
    # Positions banner, a pick's one-liner, Today's Actions' count and the Analysis scorecard
    # say a pick has a size today (the risk footer's sized rule), and the crash path reads
    # "unknown", never "ready".  It decides no hold; a wrong call tells the owner a pick with
    # no share count is "vetted for entry" and "ready to enter".
    "stock_analyzer/entry_day_view.py",
    # Added 2026-12-01 (entry-holds Batch A2), replaced 2026-12-23 (LeverageLimits B-core,
    # docs/plans/leverage-limits-b-core-spec.md C.16): decides against LEVERAGE_LIMIT_X whether
    # account leverage holds every new-position size and how much room is left under it.
    "stock_analyzer/leverage_limits.py",
    # Added 2026-12-24 (LeverageLimits C4, docs/plans/leverage-limits-b.md): measures the account's
    # flow-adjusted drawdown on the previous completed session's record, which sets the leverage
    # limit's drawdown tier (LEVERAGE_LIMIT_DRAWDOWN_X vs LEVERAGE_LIMIT_X); a wrong read sizes buys
    # past the owner's drawdown limit or holds every buy.
    "stock_analyzer/equity_drawdown.py",
    # Added 2026-12-24 (BuyWindowSplit Part 2 C1a, docs/plans/buy-window-part2-spec.md): the one
    # Watchlist card builder; the cron, and later the page and Home, decide each Watchlist name
    # through it, so a wrong change here moves every Watchlist buy call.
    "stock_analyzer/watchlist_card.py",
    # Added 2026-12-24 (BuyWindowSplit Part 2 C2, docs/plans/buy-window-part2-spec.md): decides the
    # state of the scan's Watchlist run record (ok / unchecked / failed / db_unavailable) and the
    # never-downgrade merge, which the Home lane and the Grow Today greyed list will read; a wrong
    # state reads a failed run as a checked, empty Ready set.
    "stock_analyzer/watchlist_lane.py",
    # Added 2026-12-25 (BuyWindowSplit Part 2 C3b-3, docs/plans/buy-window-part2-spec.md): words the
    # Home Watchlist lane's decision for each name (buy with its budgeted size or the no-size reason,
    # withdrawn / cooled / no-decision lines, the held-day and pre-open lines); a wrong line shows a
    # buy the lane didn't size or hides one it did.
    "stock_analyzer/watchlist_lane_view.py",
    # Added 2026-12-24 (ClusterWeightUncapped C5a + SectorCapPreTradeOnly, docs/plans/c5-group-sector-room-spec.md):
    # the post-trade sector and group rooms: how many dollars a buy may add to its sector and to the
    # correlated group it joins before SECTOR_CEILING / GROUP_CEILING, charged for today's other
    # emailed buys (worst case when a row's sector or group is unreadable). `daily_budget.allocate`
    # sizes every new buy to the smallest room, so a wrong room sizes a buy past a cap or withholds a buy.
    "stock_analyzer/cap_room.py",
    # Added 2026-12-25 (PerfDiagSellZoneEitherOr C1, docs/plans/perf-diag-sell-relay.md):
    # `held_sell_relay` decides what 📊 Performance Diagnostics states about selling one held name
    # (Act Today's call relayed; a live stop breach outside the cover; a withheld score; a Sell-signal
    # name's outcome), and `perf_advisor` is now a decision surface: its cards state that call, the
    # category picks only title, metrics and the order within a decision state.
    "stock_analyzer/held_sell_relay.py",
    "stock_analyzer/perf_advisor.py",
    # Added 2026-12-23 (LeverageLimits C5-1, CashAsOfFrozenConnection, docs/plans/c5-frozen-cash.md):
    # decides from the cash row alone whether Robinhood's cash figure is an older copy than its save
    # time (a floor that tightens the basis and the leverage gross), or unread (sizes withheld).
    "stock_analyzer/cash_as_of.py",
    # Added 2026-10-02 (review M4, owner decision): this hook is the single
    # choke-point enforcing every gate above -- Critical #2 (the push-gate
    # marker bug) shipped here and took 3 implementation rounds to fully
    # close, which is exactly the "a mistake here silently defeats
    # everything else" risk a reviewer pass is cheapest insurance against.
    # Gating itself on itself is intentional, not circular -- but a citation
    # requirement is a DIFFERENT guarantee from "pytest actually ran": the
    # citation check (below) runs BEFORE the pytest/antipattern gates (later
    # in main()), and this path wasn't covered by _touches_tested_code/
    # _TESTED_PATH_PREFIXES or tests.yml's CI filters, so a hook-only commit
    # ran zero tests anywhere until both were widened in the same commit
    # that added this entry (2026-10-02 review FIX-FIRST pass on this very
    # change -- see _touches_tested_code's own docstring for the full story).
    ".claude/hooks/pre_tool_checks.py",
    # Added 2026-10-07 (owner decision, on the second Opus review's advice):
    # the native-git fallback that enforces the citation + provenance gates
    # when THIS file's PreToolUse registration is inert -- which it currently
    # is, because Accenture's managed settings set allowManagedHooksOnly=true
    # and that blocks every project-declared hook. So git_hook_adapter.py is
    # presently the ONLY live enforcement entry point, which is precisely the
    # "a mistake here silently defeats everything else" argument that put
    # pre_tool_checks.py itself on this list. Earned it the hard way: two
    # review rounds found six blocking defects in it, including one that
    # reproduced real repo corruption (git's GIT_INDEX_FILE leaking into a
    # pytest subprocess whose fixtures then wrote to the real repo) and two
    # silent-pass bypasses the author's own tests had certified as working.
    ".claude/hooks/git_hook_adapter.py",
    # Added 2026-10-12 (audit C-M6, owner decision on Open question 3). Each
    # was reviewed only when a commit happened to touch another gate file:
    # structural_scanner.py holds G-25's actual decision
    # (`detect_new_clusters_strict`; cluster_add_gate delegates to it),
    # portfolio_thesis.py persists the weekly thesis claim, and
    # risk_metric_history.py persists the EOD risk row.
    "stock_analyzer/structural_scanner.py",
    "stock_analyzer/portfolio_thesis.py",
    "stock_analyzer/risk_metric_history.py",
    # Added 2026-10-14 (owner decision, on the ff5ef85 review's flag): the
    # pure decision db.py applies on its write path -- which daily_snapshots
    # rows a sweep may DELETE (snapshot_sweep_keep) and which market-day rows
    # save_recommendations / save_gate_suppressions / save_exit_signals_batch
    # DROP (split_non_trading_rows). A change to it alone would otherwise
    # change what db.py deletes without the review db.py itself requires.
    "stock_analyzer/write_guards.py",
    # Added 2026-11-01 (owner decision): the money numbers the owner acts on.
    # Two money bugs surfaced in them on 2026-11-01 (Home Today's P&L +22% from
    # a late-logged buy; the weekly debrief's -67% from an account row mixing
    # broker cash with lagging journal holdings), and the fix for one
    # (51dd19f) shipped unreviewed.
    "stock_analyzer/account.py",          # account_daily_snapshots net equity / leverage rows
    "stock_analyzer/daily_pnl.py",        # Home / Summary Today's P&L and its baseline repair
    "stock_analyzer/period_inputs.py",    # period account return shared by Reports and the weekly debrief
    "stock_analyzer/debrief_advisor.py",  # weekly debrief figures saved and emailed
    # Added 2026-12-26 (batch 1b C2a, docs/plans/batch-1b-golden-rule-legs.md): the weekly
    # debrief's section 4 ("Standing sell decisions": the stop-breach, EXIT / TRIM / risk-off
    # deferrals and the all-clear for each held name) and the Patterns verdict relayed from
    # Track Record; a wrong line tells the owner a name is clear, or holds, that the sell rules sell.
    "stock_analyzer/debrief_standing.py",
    # Added 2026-12-26 (batch 1b C3b, docs/plans/batch-1b-golden-rule-legs.md C3 design item 1):
    # the one assembly of the per-ticker buy / add call for 🏠 Research (and C3c Scanner, C3d
    # Catalyst). A book that isn't `_buy_book_inputs()`'s drops the group cap; a wrong mapping
    # states a different call than 📈 Analysis.
    "stock_analyzer/buy_call_relay.py",
    # Added 2026-12-26 (BuyWindowSplit Part 2 C3b-8a, docs/plans/buy-window-part2-spec.md): decides which
    # Watchlist lane and emailed-allocation names Home links into the group room, measures the pairs, and
    # extends Grow Today's `room_links`; a wrong link leaves a pair of names that move together sized as
    # unlinked and can break GROUP_CEILING.
    "stock_analyzer/lane_room_links.py",
    # Added 2026-12-27 (C4g PlanDownstreamNoLinks, owner OQ1 = A): decides which names bought or allocated
    # today a page ask (📈 Analysis, 🏠 Research, the relays) is linked to for the group room; a wrong
    # pair set sizes an ask that moves with a name bought today as if alone and can break GROUP_CEILING.
    "stock_analyzer/ask_room_links.py",
    # Added 2026-12-26 (batch 1b C3a, docs/plans/batch-1b-golden-rule-legs.md Q7): the shared
    # composite lookup and the buy / verify reconciler. A wrong class reads a withheld or ETF
    # verdict as a buy call ("go" / "Signals Agree") on every surface that asks it.
    "stock_analyzer/signal_reconciliation.py",
    # Added 2026-11-01 (bug register N1): decides which account_daily_snapshots rows
    # are stale and what a repaired row's gross book and money fields become.
    "stock_analyzer/account_snapshot_repair.py",
    "stock_analyzer/account_snapshot_autorepair.py",
    "stock_analyzer/journal_rebuild.py",  # HoldWipe: may a journal rebuild save an empty book
    "stock_analyzer/risk_banner.py",  # RiskLit: decides the Risk Analysis banner flags vs all-clear
    "stock_analyzer/account_row_trust.py",
    # Added 2026-11-02 (bug register Bal): decides the Signals headline.
    "stock_analyzer/signals_headline.py",
    # Added 2026-11-03 (bug register SecTrig): decides which band the Signals
    # sector REDUCE card is in (early / elevated / hard_cap / unchecked) from the Risk Advisor's rec.
    "stock_analyzer/sector_trigger_text.py",
    # Added 2026-11-04 (MacroGap, docs/plans/macro-sector-gate.md C1): the one
    # sector vocabulary (curated labels + provider-label translation) the macro gate matches on.
    "stock_analyzer/sector_vocab.py",
    # Added 2026-11-04 (MacroGap C2): decides blocked / clear / unknown / unchecked
    # for an entry against the macro block set, and words the unknown-sector hold.
    "stock_analyzer/macro_sector_gate.py",
    # Added 2026-12-02 (entry-holds A2-4, docs/plans/entry-holds-batch-a.md Q7): holds the
    # per-lot loss / unknown_cost rule (`lot_kind`) the wash-sale note speaks and the
    # pre-registered re-buy-after-loss readout judges on; an unreviewed edit could change
    # which buys fall in the hold cell after the pre-registration, so it is gated.
    "stock_analyzer/wash_sale_note.py",
    # Added 2026-12-02 (entry-holds A2-4): assigns the cells, episodes and verdict wording of
    # the pre-registered re-buy-after-loss test (like enter_now_readout); gated so the
    # criteria cannot drift unreviewed.
    "stock_analyzer/rebuy_after_loss_readout.py",
    # Added 2026-12-02 (MomentumNoFundamentalsLabel + JournalOffPlanBuy): decides, against
    # COMPOSITE_BUY and COMPOSITE_WEIGHTS, when Analysis / Watchlist / the Market Scanner say
    # a strong trend is capped below the Buy line and when the Journal BUY confirm says the
    # app does not rate the name a Buy; a decision surface from day one.
    "stock_analyzer/pillar_ceiling.py",
    # Added 2026-12-03 (sell-check 3C C1, docs/plans/sell-check-unread-3c.md): the sector Hard
    # Cap / Elevated, single-name ceiling and unclassified cards, moved out of risk_advisor.py
    # so they are decided without the portfolio risk metrics (and the "Tune-up checks are off"
    # note and the unscored-member lines); a wrong call drops a size limit while risk is
    # unmeasured, or fires a cap card on the wrong weight.
    "stock_analyzer/concentration_recs.py",
    # Added 2026-12-03 (sell-check 3C C4a, docs/plans/sell-check-unread-3c.md): decides which of
    # today's sell checks couldn't fully run (the de-risk check, the depth-only deterioration
    # check) and steps every all-clear down (Home header, Summary, dock, Signals, AI snapshot);
    # a wrong call reads an unchecked sell check as "nothing to act on".
    "stock_analyzer/sell_check_notice.py",
    # Added 2026-12-03 (sell-check 3C C5, docs/plans/sell-check-unread-3c.md): names the held
    # positions the deterioration exit and the risk-off de-risk trim can't assess for too little
    # history, and words the disclosure (premarket email footer, log line, Brief caption); a
    # wrong call leaves a young holding unprotected with no word, or sends an email on a
    # standing condition.
    "stock_analyzer/young_coverage.py",
    # Added 2026-12-04 (sell-check 3C C8, BenchmarkBarAge, docs/plans/sell-check-unread-3c.md):
    # decides when a VIX / S&P 500 bar is too old to clear the risk-off regime (a stale clear leg
    # is dropped to unread, a stale tripped leg is kept); a wrong call lets a stale series read
    # "calm" into the de-risk check, or hides a tripped leg.
    "stock_analyzer/benchmark_age.py",
    # Added 2026-12-04 (sell-check 3C C9, docs/plans/sell-check-unread-3c.md; joined as planned
    # after C3 built its decisions here): decides the 🔗 Risk Analysis Dashboard banner (an
    # unmeasured book is not a failure), the 📋 Action Plan size-limit fallback and its "no card"
    # sentence, and the 📡 Signals sector band and Watchlist offline wording; a wrong call reads
    # an unchecked size limit as clear, or a by-design unmeasured book as a failed build.
    "stock_analyzer/watchlist_offline.py",
    # Added 2026-12-13 (B1 C1, docs/plans/b1-conditional-exit.md; owner Q1/Q2 2026-12-13): the
    # one predicate for a "watch the close" stop (below the stop on today's price only), which
    # is a conditional exit and not a sale: which stop items count as a sale, the rider that
    # folds onto a same-name EXIT / Sell / TRIM card, the movers badge and the Log-this-sell
    # offer; a wrong call reads a sale as a watch (an exit left unflagged) or a watch as a
    # sale (a name sold or a trim suppressed on an intraday dip).
    "stock_analyzer/conditional_exit.py",
    # Added 2026-12-15 (PostEventAuto C1, docs/plans/post-event-auto.md): sets the
    # post-event Beat / In-Line / Missed verdict (classify_scenario against a typed
    # consensus, bands from constants.py) and the per-holding ADD / WATCH / PROTECT
    # advice on 📊 Post-Event Results; a wrong call auto-reads a jobs report as a
    # miss and tells the owner to trim, or files a hot CPI under the cool-CPI note.
    "stock_analyzer/macro_playbook.py",
    # Added 2026-12-15 (PostEventAuto C2, docs/plans/post-event-auto.md): decides
    # whether 📊 Post-Event Results names a Beat / In-Line / Missed outcome at all
    # (only against a typed consensus, only for this release's period, never for
    # FOMC), its basis wording and the regime-note gate; a wrong call re-creates the
    # made-up-forecast verdict that told the owner to trim.
    "stock_analyzer/post_event_verdict.py",
    # Added 2026-12-15 (batch M1 C2, TrackRecordAlphaAdvice; owner option C): decides whether
    # 🪞 Track Record gives "trust the app" / "your own entry calls are winning" advice at all
    # (BUY win-rate gap >= TRACK_RECORD_MIN_EDGE_PP AND Fisher exact at
    # TRACK_RECORD_EDGE_CONFIDENCE); a wrong call steers entries on a coin-flip sample.
    "stock_analyzer/track_record_edge.py",
    # Added 2026-12-16 (#25 C2, docs/plans/report-day-earnings.md; owner Q1-Q4): decides on a
    # report day whether the pre-report earnings call still applies (open / maybe / out /
    # closed by BMO-AMC timing and the session clock) for the Playbook, the Brief, the alerts,
    # the rebalancer and Signals; a wrong call tells the owner to sell "before the report"
    # after it is out, or drops a real pre-close trim.
    "stock_analyzer/report_window.py",
    # Added 2026-12-16 (#25 C4): the per-surface report-day sentences and decisions built on
    # report_window (Playbook "reported" card, alert, rebalance note, conditional card text,
    # Signals view); a wrong call words a trim as still due after the report is out.
    "stock_analyzer/report_day.py",
    # Added 2026-12-16 (PremarketBehindPrevCloseGuard C2, docs/plans/premarket-behind-close-guard.md;
    # owner Q1 = B): decides whether a premarket stop-breach alert goes out on a morning Yahoo's
    # last close is missing (Finnhub's close or last trade for the missing session, bounded by
    # Yahoo's high / low) and words it; a wrong call names a breach on the wrong session's price
    # or stays silent on a real one.
    "stock_analyzer/behind_close_guard.py",
    # Added 2026-12-17 (ExitSignalFlicker C1, docs/plans/exit-signal-flicker.md, pre-registered
    # 2026-12-16): replays the close-basis EXIT tier, builds the episodes, grades B and words the
    # verdict of the pre-registered flicker measurement; gated so the test cannot drift
    # unreviewed before a counted read (like rebuy_after_loss_readout).
    "stock_analyzer/exit_flicker_readout.py",
    # Added 2026-12-17 (M3a, docs/plans/m3-history.md; owner Q1-Q12 as recommended): decides
    # whether a pre-split BUY logged with a post-ex-date date is named at log time (S1) and
    # whether the split card flags it on broker evidence (S2); a wrong call hides a real
    # unapplied split or applies a second split to an already-split holding.
    "stock_analyzer/split_pre_start.py",
    # N1 C2 / C2b (2026-12-18, ThesisRebuyOldThesis; owner RA-4 option A + rule C):
    # thesis_episode decides which thesis belongs to the current holding (what the weekly
    # lane and AI Insights review) and whether Save thesis is allowed; thesis_review_status
    # decides which saved verdict the Brief "Thesis broken" button, Summary and the debrief
    # email show. A wrong call reviews an old thesis or hides a current BROKEN verdict.
    "stock_analyzer/thesis_episode.py",
    "stock_analyzer/thesis_review_status.py",
    # N1 C3 (2026-12-18, LoginThrottle): decides when the password form delays or locks
    # (per client IP + overall cap); a wrong call opens brute force or locks the owner out.
    "stock_analyzer/login_throttle.py",
    # N1 C6 (2026-12-18, ClusterWeightUncapped step 2, F-348): decides what the 🏠 Home
    # largest-correlated-group line says (measured / none / unmeasured, combined weight or
    # unreadable); the owner's 35% override rule reads it, so a false "none" or an
    # understated weight could let an override buy break that rule.
    "stock_analyzer/cluster_watch.py",
    # SectorSetInApp (2026-12-19, F-349; Design = planner PROCEED, owner Q1-Q12 + U1-U5):
    # owner_sectors holds the owner-set sector map resolve_sector reads (a sector-cap and
    # macro-gate input for app and crons); sector_coverage decides the ⑦ severity, the
    # failed-read notices, the Remove wording and the weight preview; industry_suggest
    # pre-fills the sector a gate will use (owner-signed table). A wrong call loosens the
    # 35% cap or a macro hold, or shows a clean ⑦ on an unread map.
    "stock_analyzer/owner_sectors.py",
    "stock_analyzer/sector_coverage.py",
    "stock_analyzer/industry_suggest.py",
    # LLM-1 Part B item 1 (2026-12-19, F-352): the eval runner shared with
    # scripts/llm_role_eval.py (sample, current model); in C2 it decides whether the
    # monthly check of the live decision-role models reads clean / finding / couldn't
    # run and what System Trust and the finding email say.
    "stock_analyzer/llm_eval_monitor.py",
    # YfBatchDropsTicker C1 (2026-12-19, F-353): decides which sector funds are CONFIRMED
    # leaders when some could not be read (the top N - m read funds; none when m >= N), which
    # feeds the Brief's leading-sector rank bonus, the Home tone card's "Leading:" line,
    # Grow Today's header and Catalyst Watch's flag. A wrong call gives the bonus to a fund
    # that is not leading, or reads a failed read as "nothing leading".
    "stock_analyzer/leading_sectors.py",
    # YfBatchDropsTicker C2 (2026-12-19, F-353): name the unread inputs on three market
    # readouts. macro_regime_inputs.py: which of the regime's seven signals were not read, shown
    # on the macro regime banner so a regime scored on fewer inputs is not read as scored on all.
    "stock_analyzer/macro_regime_inputs.py",
    # cross_asset_view.py: decides when the Brief shows a cross-asset line (the stress score
    # against CROSS_ASSET_STRESS_BRIEF_SCORE, or the unread signals could have reached it) and
    # what it says; a wrong call hides a stress read or shows a false one.
    "stock_analyzer/cross_asset_view.py",
    # factor_tilt_view.py: which factor funds were not measured, for the Intelligence page and
    # the LLM evidence line (`util.factor_tilt_evidence_line`); a wrong call tells the model a
    # partial lean is a full one.
    "stock_analyzer/factor_tilt_view.py",
    # YfBatchDropsTicker C3 (2026-12-19, F-353): yf_watch.py sits inside every decision-feeding
    # yf.download call (the closure returns the same frame or re-raises the same exception); an
    # edit that mutates the frame or swallows an exception would change decisions.
    "stock_analyzer/yf_watch.py",
    # Option B C1a (2026-12-20, docs/plans/option-b-research-decides.md): the one per-ticker
    # buy / add decision (entry check -> holdings unknown / unpriced -> held add -> sold today
    # -> portfolio-fit holds) that 📈 Analysis and 🏠 Research a Stock both render; a wrong call
    # offers a size the checks hold back, or holds one they pass.
    "stock_analyzer/buy_decision.py",
    # Batch 1d (2026-12-20, docs/plans/batch-1d-sell-card-text.md): states the leverage
    # stopgap's decision on new-position sizes (held / not held / couldn't be decided) on 🏠 Home
    # and 🔗 Risk Analysis, always with "no trim for leverage"; a wrong call says sizes are not
    # held when they are, or the reverse. It must never compare against the limit itself.
    "stock_analyzer/leverage_decision_text.py",
    # LeverageReadoutStaleCashMix (2026-12-28): the ONE reader of the account's leverage,
    # account-total and margin-call figures (the leverage limit's own, never journal MV + the raw
    # synced cash); a wrong figure reads leverage LOW after a margin buy.
    "stock_analyzer/account_leverage.py",
    # EtfBuyBarSplit C1 (2026-12-28, owner Q1-Q3): the ONE fund buy bar (composite, fund size,
    # up day) Grow Today delegates to and every page check reads from C2; a wrong leg buys a fund
    # under the bar or holds one Grow buys.
    "stock_analyzer/fund_buy_bar.py",
    # WatchlistLaneCall (2026-12-28; EnterNowCapturesGrowVetoed + GrowHeldNotNewNextDay): what the
    # Watchlist lane called for each Enter Now capture, and the next-day diff that decides whether a
    # name is newly Ready (sized) or Still Ready (unsized); a wrong tag re-announces or drops a buy.
    "stock_analyzer/watchlist_lane_call.py",
    # EmailUnsizedReadyOpenNow (2026-12-29): the one call on a Watchlist card for Home's lane card and
    # the morning email card (a buy only with an order line); a wrong kind tells the owner to buy a name
    # with no size, or hides a sized buy.
    "stock_analyzer/watchlist_card_call.py",
    # GrowCardNotABuy (2026-12-29): the 🏠 Grow Today pick / add card call (buy only with an order
    # line), its badge, band, sort and the tier count; a wrong kind shows a Go badge on a card
    # with no size, or hides or demotes a sized buy.
    "stock_analyzer/grow_pick_card.py",
    # HeldDayEmailBuyWords (2026-12-29): what the morning email states for the names it prints no
    # size for (the top pick, the OTHER picks, Still Ready), the subject groups and the firm-cap send
    # gate; a wrong call says buy on a held day, or skips an email that holds a buy or an exit.
    "stock_analyzer/email_day_call.py",
    # D1 own-chart hold (2026-12-29; DeteriorationLineInforms / FallingNameEnterNow, G-42 / G-42g once
    # wired): holds a new buy while the name's own chart reads EXIT and states the price it clears at;
    # a wrong read buys a falling name or holds a clean one.
    "stock_analyzer/own_chart_hold.py",
    "stock_analyzer/macro_trim_pace.py",
    # WithheldCompositeSellUnchecked S1 (2026-12-29): decides that a held name with a withheld composite
    # has no Sell-signal decision and whether Act Today's header steps down; a wrong read passes an
    # unchecked holding as clean, or hints at a sale beside a live stop.
    "stock_analyzer/withheld_sell_check.py",
    # YoungListingPolicy C0 (2026-12-29, docs/plans/young-listing-policy.md): what a young listing
    # switches off and until when (the group, stop, verdict and trend-break dates from its first
    # close, the measured-again date) and the pre-buy decision block on the override pages; a wrong
    # date or line hides an unprotected buy or a book-wide buy hold.
    "stock_analyzer/listing_age.py",
    "stock_analyzer/young_listing.py",
    # D1 C5 (2026-12-29, FallingNameEnterNow): words and orders the 📋 names the morning email lists but
    # does not buy; a wrong line states a hold that isn't there, hides one, or reads as a buy offer.
    "stock_analyzer/email_held_list.py",
    # D1 C5 fix B1 (2026-12-30): the one call ("not a buy" / "no decision") and reason a name Grow Today
    # holds is stated with, on the email and the 📋 Watchlist page; a wrong call states a firm hold as a
    # check that couldn't run, or the reverse, on a surface the owner buys from.
    "stock_analyzer/grow_veto_kind.py",
    # XcheckStraddleStop S2b (2026-12-30): decides a held stop whose two price sources disagree around
    # it during the session (a close breach still sells and is never demoted; a live-only breach or a
    # disputed last close is a watch that pauses adds); a wrong call sells on a data fault or hides a
    # real breach on 🔴 Act Today.
    "stock_analyzer/stop_price_dispute.py",
    # DisputeGraceRepeats (2026-12-31, owner A' 2026-12-30): from the second consecutive disputed close
    # (the app recorded a straddle on the close before, in the session before), the close the stop
    # rule checks decides (a sale built and cleared like an undisputed close breach, or no stop sale);
    # without that record, a fresh watch. A wrong read sells on a data fault or leaves a real breach unsold.
    "stock_analyzer/stop_dispute_repeat.py",
    # App-value test readout (2026-12-31, owner go; docs/plans/app-value-test.md, frozen 2026-12-31):
    # computes T1 / P and picks the §4 building decision at the 2027-02-15 / 2027-06-30 reads; an
    # unreviewed edit could change a frozen test before its read (like exit_flicker_readout).
    "stock_analyzer/app_value_readout.py",
    # XcheckRateLimitCachedClean (2026-12-30, lane B ESDP spec v4 §1): decides whether a price
    # cross-check read counts as checked and may be cached (a rate-limited read is used this render,
    # never cached) and the line that names held names with no reading; a wrong call caches a
    # rate-limited read as a clean check, or passes an unchecked holding as checked, on 🔴 Act Today.
    "stock_analyzer/xcheck_read.py",
    # ESDP O4 F10 / Q2a (2026-12-30, c:/tmp/planner_1230/esdp_o4_v11.md §3.1): decides whether the
    # day's price cross-check history row is overwritten, written only if absent, or skipped; a wrong
    # call lets an evening or cross-midnight reading replace the in-session one the stop-dispute lag
    # read grades, or writes a mislabelled day's row.
    "stock_analyzer/xcheck_history_write.py",
    # Q8 (2026-12-30, c:/tmp/lane_c/dc_phase1/q8_protect_spec.md): decides what each 📅 Pre-Event
    # Playbook position line says about a sale (relays 🏠 Act Today's call per name, or "No
    # decision" when it can't be read); a wrong call states "no sale" beside a sale, or sizes one
    # from a stale book.
    "stock_analyzer/macro_protect_relay.py",
    # WatchlistHeldSetIgnoresBroker B1+B2 (2026-12-31, c:/tmp/planner_1230/whsib_spec_v3.md +
    # v3_1 + v3_2_lead): decides which names count as already held for a new-buy call (journal
    # holdings + today's logged buys + Robinhood-only names) and the one drift verdict the
    # protective email reads; a wrong call offers a sized new buy on a name already owned, or
    # hides a real "Not protected" name.
    "stock_analyzer/broker_held.py",
    # Decision-consistency Phase 1 (2026-12-31, docs/plans/decision-consistency.md; spec
    # c:/tmp/lane_c/dc_phase1/spec_v2.md v2.2): the registry of which surface may state which
    # decision, the ratchet test that fails when a new screen or email states a buy / size / sell
    # without relaying the owner, and the shrink-only baseline of known second voices; a wrong
    # entry lets a new second voice ship unseen, or files a real one as relay or noise.
    "stock_analyzer/decision_surfaces.py",
    "scripts/decision_surface_baseline.tsv",
    "tests/test_decision_surfaces.py",
    "tests/_decision_surface_ast.py",
    # Group 4 C3 (2026-12-30, c:/tmp/lane_c/group4/spec_v2.md §4): states 🏠 Grow Today's firm
    # same-day hold on the buy pages (which lists bind, freshness, wording); a wrong call sizes a
    # name Grow holds today, or holds one Grow does not.
    "stock_analyzer/grow_page_hold.py",
    # ClusterWeightUncapped C1 (2026-12-20, docs/plans/cluster-weight-b-c.md): decides the
    # correlated-group cap (GROUP_CEILING) for every buy and add once wired (C2); a wrong call
    # buys into a group over the cap or holds a buy the cap allows.
    "stock_analyzer/group_cap.py",
    # ClusterWeightUncapped C2a (2026-12-20): adapts the group cap to Grow Today / Watchlist /
    # Analysis / Home; a wrong adapter fails a hold open or holds a clear buy.
    "stock_analyzer/group_cap_surfaces.py",
    # HealthOtherDimensionCopy C1 (2026-12-25, docs/plans/health-decision-lines.md): words the
    # app's decision on each 🏆 Health improvement line (beta, correlation, score sales, spread).
    "stock_analyzer/health_decisions.py",
    # Batch 2 C2c (2026-12-20, docs/plans/batch-2-buys-surface.md, owner Q8): decides which
    # names the sector scan and the movers scan did NOT read, why, and the Scanner / Grow Today
    # lines that say "no momentum call" / "no buy decision" on them; counts the names the
    # reach funnel screened (what was read, never what was asked for); decides which Grow
    # days show those lines. A wrong call reads a name that was never checked as screened.
    "stock_analyzer/scan_coverage.py",
    # Batch 1e C1 (2026-12-21, docs/plans/rr-leg-and-room.md, owner Q1-Q8): the entry R:R bar
    # in the shared Analysis / Research buy decision, and whether a name is Grow Today's own
    # call; a wrong call prints a size beside a poor entry or holds a Grow Today pick.
    "stock_analyzer/entry_rr_hold.py",
    # B3 / entry timing C1 (2026-12, docs/plans/entry-timing.md, owner 2026-12-21): the live
    # price-stretch entry check (G-40). Holds a not-held new entry more than
    # ENTRY_STRETCH_MAX_ATR ATRs above its 20-day average outside Grow Today's lane; a wrong call
    # sizes a chase, or holds a name that is fine. A stretch that can't be measured must hold
    # as an abstention, never read as clear.
    "stock_analyzer/entry_stretch.py",
    # Batch 1e C2 (2026-12-21, docs/plans/rr-leg-and-room.md, owner Q5 = B): the shared buy ask
    # 📈 Analysis and 🏠 Research a Stock both size, and Research's "Buy today" only on a
    # whole share; a wrong call says "Buy today" where Analysis gives no shares.
    "stock_analyzer/buy_size.py",
    # Batch 1b C1a (2026-12-21, docs/plans/batch-1b-golden-rule-legs.md, owner Q1 = B): the one
    # decision line 📈 Analysis states under a ticker's verdict (a new user-facing decision
    # surface); it relays the entry / add call or Act Today's sell state, so a wrong branch
    # tells the owner a held Sell is sold when it is not, or a held name's add when it is not.
    "stock_analyzer/analysis_verdict_line.py",
    # B2-lite C2 (2026-12-21, docs/plans/lane-b-design-risk-check.md §3, owner B6): decides
    # whether the 09:45 cron scan lane goes red (more than SCAN_UNREAD_OUTAGE_FRAC of the
    # requested sector-scan names unread) and writes the morning email's reach line; a wrong
    # call reads a mostly-unread scan as clean, or tells the owner a name was ranked when it wasn't.
    "stock_analyzer/cron_reach_lines.py",
    # RiskOffRepeatsAfterLog C1 (2026-12-22, docs/plans/risk-off-repeats.md): nets the risk-off
    # trim against the name's logged SELLs in today's sale window; a wrong call proposes a second
    # 25% sale of a trim the owner already made, or hides a trim that is still owed.
    "stock_analyzer/risk_off_session.py",
    # RiskOffRepeatsAfterLog C1 (Opus review fold-in): `shares_sold_between` is the count that
    # decides whether a protective risk-off sale is suppressed as already done.
    "stock_analyzer/sold_today.py",
    # TuneupSellNotDecided A4 C1 (2026-12-22, docs/plans/tuneup-sell.md): decides what the Tune-up
    # / Risk Analysis beta card tells the owner to do today (unread / risk_off / unchecked /
    # act_sells_subject / no_trim) and the margin-call line; a wrong call proposes a beta sale
    # beside Act Today, or reads a failed check as "no trim".
    "stock_analyzer/tuneup_decision.py",
    # RiskOffCompoundsAcrossSessions C2 (2026-12-22, docs/plans/risk-off-repeats.md): paces the
    # risk-off trim across sessions (a covered trim is held until SPY is 5% below the close of the
    # day it began, a part-followed trim carries its remainder); a wrong call re-proposes a trim
    # already sold, or holds a trim still owed.
    "stock_analyzer/risk_off_pace.py",
    # A4 C2 (2026-12-22, docs/plans/tuneup-sell.md): decides what the Sharpe / drawdown / volatility /
    # tail-risk cards, the OK captions, the Risk Analysis banner (its green check), the metric tiles
    # and tooltips tell the owner today (a read of Act Today's sales, never a sale of their own); a
    # wrong call reads a failed Act Today check as "no sale", or a banner green check on an
    # unmeasured metric.
    "stock_analyzer/risk_card_decision.py",
    # FixedPctTrimRepeatsAfterLog C1 (2026-12-22, docs/plans/fixed-pct-trim-repeats.md): nets the
    # deterioration trim (and its fold floor) and the stop profit-lock trim against today's logged
    # sales; a wrong call proposes a second 25% sale of a trim already followed, or hides one still owed.
    "stock_analyzer/fixed_trim_session.py",
    # A4 C3b-1 (2026-12-22, docs/plans/tuneup-sell.md "C3 build spec"): the >18% Act Today
    # single-name trim; decides and sizes a sale. A wrong call sells too much or too little of the
    # biggest holding, or trims a name the earnings rule owns.
    "stock_analyzer/concentration_trim.py",
    # A4 C3b-2 (2026-12-22): decides which rec_events types the EOD cron stops writing
    # (RETIRED_REC_TYPES) and how the app's own calls are credited (direction / confirming-trigger
    # maps). A wrong entry stops a live history writer or credits a sale to the wrong call.
    "stock_analyzer/rec_events_readout.py",
    # A4 C3a-i (2026-12-22): decides what the 🔧 Tune-up / 🔗 Risk Analysis single-name card tells
    # the owner today (relays Act Today's sale of the name, says why there is no trim, or "no
    # decision"; fails closed when a trim is due but Act Today has none). A wrong call says "no
    # trim" about a name the size rule trims, or hides a due trim.
    "stock_analyzer/single_name_decision.py",
    # FixedPctTrimRepeatsAfterLog C2 (2026-12-22): nets the deterioration and stop profit-lock trims
    # against the shares sold since the name's last high (earlier buys floor the count, an unreadable
    # count holds with a line). A wrong count proposes a trim already followed, or hides one still owed.
    "stock_analyzer/fixed_trim_pace.py",
    # A4 C3a-ii (2026-12-22): decides what a 📡 Signals trim / review card tells the owner today
    # (relays Act Today's sale of the name or why there is none, and whether the "Sell per Act
    # Today" button is offered). A wrong call offers a sell button for a name Act Today does not
    # sell, or hides the sale it does make.
    "stock_analyzer/signals_card_decision.py",
    # SellSignalEitherOr (2026-12-22): decides the Act Today Sell-signal call: one sized trim
    # (SELL_SIGNAL_TRIM_PCT) netted against sales since the last material buy, the 50% pre-report
    # trim or a Strong Sell's full exit inside the earnings window, and the Playbook relay. A wrong
    # call sizes the wrong sale, exits a name the rule only trims, or holds one through its report.
    "stock_analyzer/sell_signal_trim.py",
    # A6 StaleAfterTradeShowsDecisions C1a (2026-12-23): decides whether Home's Brief memo is still
    # the Brief for today's book (current / changed / unread / offline), which names a trade touched
    # or sold, and whether each Act / review call is name-level (it may stand) or book-level (it is
    # withheld). A wrong call lets a pre-trade sale, trim or add stand after the book changed.
    "stock_analyzer/stale_withhold.py",
    # Added 2026-12-23 (YahooCloseLagNoFallback C1): decides which history frame (the stale
    # one or a re-read) a held sell stop is built from; a wrong call keeps old stops all day.
    "stock_analyzer/stale_history_refetch.py",
    # Added 2026-12-23 (HistoryHoleInvisible, option F): decides which trailing-stop candidates
    # count after a trading day missing from the price history, and whether a held stop may be
    # stored; a wrong call lets a gapped (too high) stop sell or be saved for good.
    "stock_analyzer/history_holes.py",
    # Added 2026-12-23 (YahooCloseLagNoFallback C2): states, per name, the stop the stop check
    # is using when Yahoo's history lacks a day (behind / gap) and which email footer lines
    # print; a wrong call tells the owner a limited stop is a full one, or the reverse.
    "stock_analyzer/behind_stop_line.py",
    # Added 2026-12-23 (IndexReadMissingSession C1): decides whether the last two index bars are
    # ONE session apart (a day move) or a gap, and words the missing day; a wrong call labels a
    # multi-day move as today's tone, so Grow Today buys on a down day or holds on a bull one.
    "stock_analyzer/index_move.py",
    # Added 2026-12-25 (RiskAdvisorElevatedVsRoom C1): the one place that says which concentration
    # band a sector / single-name weight is in (under the cap, held at the cap, trim) and how the
    # raw sector share is read and printed; a wrong band holds a buy that fits or trims a sector
    # that is under its trigger.
    "stock_analyzer/concentration_band.py",
    # Added 2026-12-25 (RiskAdvisorElevatedVsRoom C2): words the sector no-trim decision on Risk
    # Analysis, the Trade Journal and Health and decides when it is withheld (unread Act Today
    # read, unpriced holding); a wrong call states "no trim" on a book it could not check.
    "stock_analyzer/sector_no_trim.py",
    # Added 2026-12-25 (VerifyWithBrokerLines, d5f0d6cd): words what stands while a price or
    # fundamentals read is unverified (the 🏠 Home price cross-check banner, 📈 Analysis's note and
    # withheld-fundamentals line, which relays Grow Today's call); a wrong line states a call stands
    # that Act Today / Grow Today does not make, or hides one it does.
    "stock_analyzer/unverified_read.py",
    # Added 2026-12-25 (XcheckBuyHold C1, docs/plans/xcheck-buy-hold.md): the price-dispute entry
    # hold. Decides, from the price cross-check's own flags and the measure-time clock, whether a
    # not-held new entry is held because its two price sources disagree, and the unchecked note;
    # a wrong call sizes a buy on a price the cross-check disputes, or holds a name whose
    # sources agree.
    "stock_analyzer/price_dispute_hold.py",
    # Added 2026-12-26 (XcheckGrowTodaySize C1, docs/plans/xcheck-buy-hold.md): the per-run
    # price cross-check reader Grow Today's slot-fill loops consult. Decides which names are
    # read (one batch, a refill one call), that a paused / failed read is the unchecked note and
    # never a hold or a pass, and which names read DISPUTED; a wrong read holds a name whose
    # sources agree or sizes a buy on a price the cross-check disputes.
    "stock_analyzer/price_check_run.py",
    # Added 2026-12-26 (XcheckGrowTodaySize C3a, docs/plans/xcheck-grow-today.md): the lines
    # Home says under Grow Today for a name Grow held on a price dispute. Decides whether the name
    # still holds an unreleased Grow-source email allocation (its room stays reserved, the release is
    # offered) or is simply not a buy today; a wrong line calls a held name a buy, or a reserved
    # room free.
    "stock_analyzer/grow_price_held_view.py",
    # Added 2026-12-26 (BuyWindowSplit Part 2 C4a, docs/plans/one-buy-window.md): the one sizing entry
    # point of 📋 Watchlist / 📈 Analysis / 🏠 Research and the relays. Decides that no buy is sized
    # outside the session, that Home's cache must describe an open session, that a name Home withdrew
    # is never a reserved size, that a page never shows more shares than Home gave a candidate (none
    # when Home has none), and which Watchlist names get no size; a wrong rule sizes a buy past a cap
    # or after the close.
    "stock_analyzer/page_sizing.py",
    # Added 2026-12-26 (BuyWindowSplit Part 2 C4b, docs/plans/one-buy-window.md): the decision one
    # Ready to Enter card states once Home is the only sizer (green only with a whole share), Home's
    # reason for a name with no size, and the card text that never says "open the position" beside
    # a no-size decision; a wrong view shows a buy with no size or hides one that is sized.
    "stock_analyzer/watchlist_mirror.py",
    # Added 2026-12-27 (A8 ResearchReportPack R1): the report's and 📈 Analysis's Buy-line / held-line
    # distances, computed from COMPOSITE_*; a wrong line misstates how far a name is from a buy, an
    # add or a trim.
    "stock_analyzer/verdict_distance.py",
    # Added 2026-12-27 (A8 ResearchReportPack C1-b1): the 📄 Full report's decision sections (check
    # rows, what would change the call, the stop / dollar figures and the Next step), relayed from the
    # Research box's decision; a wrong row shows a check as passed or offers a step the app's decision
    # doesn't make.
    "stock_analyzer/research_report.py",
    # Added 2026-12-27 (A8 ResearchReportPack C2-2b): the 📄 Full report's HTML: the check icons (a
    # wrong icon shows a check as passed), the Hide values masking of the owner's money and the section
    # order.
    "stock_analyzer/research_report_html.py",
    # Added 2026-12-27 (A8 ResearchReportPack C3): the 📄 Full report's price chart. It draws a stop
    # line, the entry zone and support / resistance only where the report states them, and hides the
    # owner's trades under Hide values; a wrong gate draws a level or zone that disagrees with the call.
    "stock_analyzer/report_chart.py",
    # Added 2026-12-28 (PickZoneGuardEmailOnly, owner option E): the one buy line a top pick states on
    # the morning email, the 11:30 pull-back card and 🏠 Grow Today ("between $lo and $hi · stop $S";
    # "at $hi or less, while above the $S stop"), and when no line exists (no shares, a bad band, the
    # size's price outside the band); a wrong rule invites a buy below the stop or above the limit.
    "stock_analyzer/pick_order.py",
    # Added 2026-12-28 (GroupReReadAfterTrade, owner option C′ with guards): re-decides Grow Today's
    # pick / add group-room stamps against the POST-trade group read before the budget republish, and
    # drops every stamp when that read can't be used; a wrong stamp sizes a buy past `GROUP_CEILING`.
    "stock_analyzer/group_restamp.py",
}


def _gate_files_staged(staged: list[str]) -> list[str]:
    return [f for f in staged if f in _GATE_FILES]


def _touches_tested_code(staged: list[str]) -> bool:
    """Files a passing suite actually says something about.

    app.py and cron_runner.py are included (2026-08-28) even though no test
    imports them: tests/test_repo_hygiene.py byte-compiles BOTH, so the suite
    is the only gate that catches a syntax error in the two entrypoints -- and
    app.py is the largest file in the repo with no unit coverage of its own.
    Leaving them out meant an app.py-only commit ran no suite here AND none in
    CI (.github/workflows/tests.yml path filters omitted them too, fixed in the
    same commit), so the single push-time run was the only execution -- in the
    local .venv, which does not match production's pinned dependency set.

    .claude/hooks/ added 2026-10-02 (review M4 follow-up): this hook was just
    added to _GATE_FILES, so its own commits now require a review citation --
    but a citation requirement alone is NOT the same guarantee as "pytest
    actually ran." Without this line, a hook-only commit triggered zero gates
    here (this exact path wasn't in _TESTED_PATH_PREFIXES either) AND zero in
    CI (tests.yml's path filters didn't cover it), so the hook that enforces
    every other gate could ship with no test run at all -- the same shape of
    false reassurance Critical #2 found in a different corner of this file.

    _TESTED_CONFIG_FILES/_TESTED_CONFIG_PREFIXES added 2026-10-13 (audit
    2026-10-11 Low-C) -- see those tuples' comment. Now delegates to
    _is_tested_path: the two had become the same predicate, and keeping a
    second inline copy is how they drift apart.
    """
    return any(_is_tested_path(f) for f in staged)


def _touches_scanned_code(staged: list[str]) -> bool:
    """Files the anti-pattern gate scans (mirrors TARGETS in check_antipatterns.py),
    plus the scanner's own definition and baseline (_SCANNER_CONFIG_FILES): a
    baseline edit can absorb a new instance, so it must re-run the scan."""
    return any(
        f == "app.py" or f == "cron_runner.py" or f.startswith("stock_analyzer/")
        or f in _SCANNER_CONFIG_FILES
        for f in staged
    )


_SHELL_SEPARATORS = ("&&", "||", ";", "|", "&")

# Git GLOBAL options (ones that can appear BETWEEN `git` and the subcommand,
# e.g. `git -C <dir> commit`, `git -c <k>=<v> commit`) that consume a
# SEPARATE following token as their value. `-C`/`-c` are the two the
# 2026-10-02 review found bypass every gate here (Medium #5 / bypass 2) --
# before this fix, `git -C <dir> commit` matched neither the old literal
# `\bgit\s+commit\b` regex nor this file's own "git" immediately-followed-by
# "commit" scan, so it silently skipped every check. A few other common
# value-taking global options are included so the same gap doesn't recur for
# them.
_GIT_GLOBAL_OPTS_WITH_VALUE = (
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix",
    "--config-env",  # added 2026-10-02 review FIX-FIRST pass, non-blocking #1
)


def _skip_git_global_opts(toks: list, i: int) -> int:
    """Given `toks[i] == "git"`, returns the index of the SUBCOMMAND token
    (e.g. "commit", "push"), skipping over any global options in between --
    `git -C <dir> commit`, `git -c user.name=x commit`, `git --no-pager
    commit`, etc. A bare boolean global flag (no value) is skipped one token
    at a time; `len(toks)` is returned if the command runs out before a
    subcommand token appears."""
    j = i + 1
    while j < len(toks):
        t = toks[j]
        if not t.startswith("-"):
            return j
        if t in _GIT_GLOBAL_OPTS_WITH_VALUE and j + 1 < len(toks):
            j += 2
            continue
        if any(t.startswith(opt + "=") for opt in _GIT_GLOBAL_OPTS_WITH_VALUE):
            j += 1
            continue
        j += 1
    return j


def _find_subcommand_start(toks: list, subcommand: str) -> int | None:
    """Index of the `git` token that begins a `git <subcommand>` invocation
    within `toks`, tolerating global options between `git` and the
    subcommand. `None` if no such invocation is found. Mirrors the original
    scan's "last match wins" precedence when `git <subcommand>` appears more
    than once (e.g. chained/piped commands)."""
    found = None
    for i, t in enumerate(toks):
        if t == "git":
            sub_i = _skip_git_global_opts(toks, i)
            if sub_i < len(toks) and toks[sub_i] == subcommand:
                found = i
    return found


def _literal_subcommand_re(subcommand: str) -> "re.Pattern":
    """A literal-adjacency regex (`git <subcommand>`), unaffected by shlex's
    quoting rules -- catches a path-qualified `/usr/bin/git commit`, a
    `bash -c "git commit ..."` wrapper, and any heredoc/here-string whose
    BODY contains an apostrophe (which makes `shlex.split` raise
    `ValueError` on an unterminated quote). None of these need real
    tokenization; they only need the literal substring to appear somewhere
    in the raw command text. Its only false-positive mode is matching
    "git <subcommand>" appearing inside a commit MESSAGE string, which is
    the safe failure direction -- an unnecessary gate run, never a missed
    one (2026-10-02 review FIX-FIRST pass, Blocking 1)."""
    return re.compile(rf"\bgit(?:\.exe)?\b\s+{re.escape(subcommand)}\b")


def _tolerant_subcommand_re(subcommand: str) -> "re.Pattern":
    """Matches `git <subcommand>` across git GLOBAL options (`-C <dir>`,
    `-c <k>=<v>`, `--no-pager`, etc.) between `git` and the subcommand,
    WITHOUT needing shlex tokenization -- so it still fires when
    `shlex.split` can't parse the command at all (the same
    apostrophe-in-heredoc-body case `_literal_subcommand_re` also covers,
    kept as a second, overlapping leg since this one additionally tolerates
    the `-C`/`-c` case the literal regex alone does not). Each `-OPT [VALUE]`
    pair is matched permissively (a bare option token, optionally followed by
    a non-dash value token) rather than validated against the real global-
    option vocabulary -- regex backtracking resolves the ambiguity when a
    trailing bare flag's optional value-slot could otherwise swallow the
    subcommand token itself (2026-10-02 review FIX-FIRST pass, Blocking 1)."""
    return re.compile(
        rf"\bgit(?:\.exe)?\b(?:\s+-\S+(?:\s+[^\s-]\S*)?)*\s+{re.escape(subcommand)}\b"
    )


def _has_git_subcommand(command: str, subcommand: str) -> bool:
    """True if `command` contains a `git <subcommand>` invocation.

    Fails CLOSED toward detection (biases toward "yes, this is a
    commit/push", which only costs an unnecessary gate run) via THREE
    independent legs, ORed together -- any one saying True is enough:
      1. `_literal_subcommand_re` -- a plain-text regex, unaffected by
         shlex's quoting rules.
      2. `_tolerant_subcommand_re` -- additionally tolerates git global
         options between `git` and the subcommand, still without real
         tokenization.
      3. The tokenized scan (`_find_subcommand_start`) -- the most PRECISE
         of the three (correctly handles multiple/chained global options,
         quoted values containing spaces, etc.) but returns nothing useful
         whenever `shlex.split` can't parse the command at all.

    A prior version of this function used (3) ALONE, which was a real
    regression (2026-10-02 review FIX-FIRST pass, Blocking 1): it silently
    stopped detecting a path-qualified `/usr/bin/git commit`, a
    `bash -c "git commit ..."` wrapper, and any heredoc/here-string whose
    BODY contains an apostrophe -- all of which the OLD literal-adjacency
    regex this replaced (2026-10-02 review, Medium #5 / bypass 2) used to
    catch correctly. Never trust the tokenized leg alone again."""
    if _literal_subcommand_re(subcommand).search(command):
        return True
    if _tolerant_subcommand_re(subcommand).search(command):
        return True
    try:
        toks = shlex.split(command, posix=True)
    except ValueError:
        return False
    return _find_subcommand_start(toks, subcommand) is not None


def _tokens(command: str, subcommand: str = "commit") -> list:
    """Tokens of the `git <subcommand>` SEGMENT only, not the whole compound
    command (defaults to "commit" -- the only subcommand every other caller
    in this file actually scopes to).

    Scoping matters: option scanning over an entire `A && git commit -m "..."`
    string lets an EARLIER segment's flags win. Verified cases this prevents --
    `sort -m a.txt && git commit -m "feat(x): y"` would collect BOTH -m values,
    so the joined message no longer starts with "feat" and the provenance gate
    silently passes with no warning (the message isn't empty); and
    `ls -la && git commit` would see the `-a` from `ls` and union unstaged
    files. Same fail-open class as the `-am` bug, just lower probability.
    """
    try:
        toks = shlex.split(command, posix=True)
    except ValueError:
        return []

    start = _find_subcommand_start(toks, subcommand)
    toks = toks[start:] if start is not None else toks

    for i, t in enumerate(toks):
        if t in _SHELL_SEPARATORS and i > 0:
            return toks[:i]
    return toks


def _git_global_opts(tokens: list) -> list:
    """The GLOBAL options between `git` and the subcommand in a tokenized
    `git <subcommand> ...` segment (as `_tokens` returns it) -- e.g. for
    `["git", "-C", "/some/dir", "commit", "-m", "x"]` returns
    `["-C", "/some/dir"]`. Empty when `tokens` doesn't start with `git`
    (including empty/unparseable `tokens`) -- see `_cwd_redirect_mismatch`,
    which reads "no global options" as "nothing to check", the safe
    default (2026-10-02 review FIX-FIRST pass, Blocking 3)."""
    if not tokens or tokens[0] != "git":
        return []
    sub_i = _skip_git_global_opts(tokens, 0)
    return tokens[1:sub_i]


def _toplevel(extra_opts: list) -> str | None:
    """The working-tree root `git <extra_opts> rev-parse --show-toplevel`
    would resolve to -- lets GIT ITSELF resolve any stacked/relative `-C`/
    `--git-dir`/`--work-tree` options rather than re-implementing that
    logic here. None on any failure (git not found, bad `-C` target, not a
    repo, etc.) -- callers must treat that as "can't confirm, block", never
    as "no redirect" (2026-10-02 review FIX-FIRST pass, Blocking 3)."""
    try:
        r = subprocess.run(
            ["git", *extra_opts, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=10,
            encoding="utf-8", errors="replace",
        )
        out = r.stdout.strip()
        return out if r.returncode == 0 and out else None
    except Exception:
        return None


def _cwd_redirect_mismatch(tokens: list) -> bool:
    """True when a git global option in `tokens` (e.g. `-C <dir>`,
    `--git-dir=...`, `--work-tree=...`) redirects git to operate on a
    DIFFERENT working tree than the one this hook process itself is running
    in. **Confirmed-covered shape is `-C <dir>` — a bare `--git-dir=<other>`
    with NO accompanying `--work-tree` is NOT reliably caught**: `rev-parse
    --show-toplevel` in that shape can still resolve to the hook's OWN cwd
    (there's no working-tree redirect to detect), so the comparison below
    can trivially "match" while the actual commit/push still targets the
    other repo's index (2026-10-02 confirmation-pass non-blocking #2 — the
    module docstring previously overstated this as fully closed; it isn't).
    Every other git-querying helper in this file (`_get_staged_files`,
    `_write_tree`, `_head_tree`, `_tested_paths_dirty`, pytest's own
    relative `tests/` path, the antipattern scan's `os.getcwd()`) still
    reads the HOOK's own cwd, never a redirected target -- so if this
    returns True and the caller proceeds anyway, every gate would silently
    evaluate the WRONG repo, and a push-time "HEAD's tree already passed...
    IN FULL" message could even describe the wrong checkout (2026-10-02
    review FIX-FIRST pass, Blocking 3). Callers must BLOCK on True, not
    attempt to gate the other directory -- that's the deliberately simple
    fix here.

    Returns False (no redirect / nothing to check) when there are no global
    options -- the common case, and the only one `_git_global_opts` can
    even detect (an unparseable command yields empty tokens, so this is
    also the same known gap `_has_git_subcommand`'s tokenized leg has: a
    `cd <dir> && git ...` redirect, or any command whose tokens couldn't be
    resolved at all, is NOT caught here either -- see the module docstring).
    Fails CLOSED (True, i.e. "block") when either toplevel can't be
    resolved, since an unresolvable comparison is not a confirmed match."""
    extra = _git_global_opts(tokens)
    if not extra:
        return False
    target = _toplevel(extra)
    here = _toplevel([])
    if not target or not here:
        return True
    t1, t2 = os.path.realpath(target), os.path.realpath(here)
    if os.name == "nt":
        t1, t2 = t1.casefold(), t2.casefold()
    return t1 != t2


def _is_short_opt(token: str, letter: str) -> bool:
    """True for a short option carrying `letter`, INCLUDING inside a cluster.

    `-am` is one token, not two, so a whole-token `== "-m"` comparison misses
    it entirely. That gap let `git commit -am "feat(x): y"` skip the provenance
    gate outright (2026-08-15 review finding). Matches `-m` and `-am`, and for
    value-taking options only when `letter` is LAST in the cluster -- `-am`
    takes its value as the next argv element, whereas in `-ma` the `a` would be
    consumed as the message text by git itself.
    """
    return bool(re.fullmatch(rf"-[A-Za-z]*{letter}", token))


def _has_flag(tokens: list, letter: str, *long_forms: str) -> bool:
    """True if a short flag (bare or clustered) or any long form is present."""
    for t in tokens:
        if t in long_forms or re.fullmatch(rf"-[A-Za-z]*{letter}[A-Za-z]*", t):
            return True
    return False


# `git commit`'s OWN options (as opposed to the global ones in
# _GIT_GLOBAL_OPTS_WITH_VALUE, which appear BEFORE the subcommand) that
# consume a separate following token as their value. Short forms resolved via
# _is_short_opt (handles clustering, e.g. a trailing `-m` in `-qm`); long
# forms via the `--opt value` / `--opt=value` convention. Deliberately NOT
# exhaustive of every git-commit option -- scoped to the value-taking ones,
# since anything else is either a no-value flag (skip one token) or a
# positional pathspec (keep).
_VALUE_SHORT_OPTS = ("m", "F", "c", "C", "t")  # -m/-F/-c/-C/-t all take a value
_VALUE_LONG_OPTS = (
    "--message", "--file", "--reuse-message", "--reedit-message",
    "--fixup", "--author", "--date", "--template", "--cleanup", "--squash",
    # Added 2026-10-02 (review FIX-FIRST pass, non-blocking #1): these fail
    # CLOSED today (over-including -- their value-token is skipped as an
    # option, never mistaken for a pathspec, so missing them was never a
    # gate-bypass, just noise), but cheap to close in the same pass.
    "--trailer", "--pathspec-from-file",
)


def _commit_args(tokens: list) -> list:
    """`tokens` minus the leading `git` + any global options + the `commit`
    subcommand itself -- i.e. just commit's own options and pathspecs. Empty
    if `tokens` doesn't actually start with a `git commit` invocation."""
    if not tokens or tokens[0] != "git":
        return []
    sub_i = _skip_git_global_opts(tokens, 0)
    if sub_i >= len(tokens) or tokens[sub_i] != "commit":
        return []
    return tokens[sub_i + 1:]


def _pathspec_args(tokens: list) -> list[str]:
    """Positional (non-option) arguments on a `git commit` invocation --
    these are PATHSPECS, which git stages and commits directly regardless of
    the index: `git commit -m "..." <file>` commits `<file>` even when it was
    never `git add`-ed. `_get_staged_files`'s index-only read (`git diff
    --cached`) is blind to this, so a commit made entirely this way used to
    skip the citation gate and pytest/antipattern gates outright (2026-10-02
    review, Medium #5 / bypass 1)."""
    args = _commit_args(tokens)
    out = []
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--":
            out.extend(args[i + 1:])
            break
        if t.startswith("--"):
            if t in _VALUE_LONG_OPTS and i + 1 < len(args):
                i += 2
            else:
                i += 1  # bare long flag, or an `--opt=value` form (one token)
            continue
        if t.startswith("-") and t != "-":
            if any(_is_short_opt(t, letter) for letter in _VALUE_SHORT_OPTS) and i + 1 < len(args):
                i += 2
            else:
                i += 1
            continue
        out.append(t)
        i += 1
    return out


def _read_pathspec_file(path: str) -> list[str]:
    """The pathspec entries named by a `--pathspec-from-file=<path>` value --
    read directly rather than threaded through to `git diff` as the same
    flag, since `git diff` rejects `--pathspec-from-file` outright on this
    project's git version (confirmed via a real invocation: "error: invalid
    option"), even though `git commit`/`git add` accept it. `-` (stdin) is
    unresolvable here, same as `_commit_message_text`'s `-F -` case -- the
    hook has no way to see stdin, so it returns `[]` rather than guessing.
    Empty on any read error, matching this file's existing fail-open style
    for anything pathspec-shaped (2026-10-02 review FIX-FIRST pass,
    Blocking 4)."""
    if path == "-":
        return []
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return [line.strip() for line in f if line.strip()]
    except Exception:
        return []


def _pathspec_from_file_arg(tokens: list) -> str | None:
    """The value of `--pathspec-from-file[=<file>]` on a `git commit`
    invocation, if present -- a bulk pathspec-list file, same bypass class
    as a positional pathspec argument: git commits whatever it names
    directly, regardless of the index (2026-10-02 review FIX-FIRST pass,
    Blocking 4). `--pathspec-from-file` is itself added to `_VALUE_LONG_OPTS`
    so `_pathspec_args`'s own scan skips over it (and its value) correctly
    rather than misreading the value as a literal pathspec."""
    args = _commit_args(tokens)
    for i, t in enumerate(args):
        if t.startswith("--pathspec-from-file="):
            return t.split("=", 1)[1]
        if t == "--pathspec-from-file" and i + 1 < len(args):
            return args[i + 1]
    return None


def _read_message_file(path: str) -> str:
    """Read a commit-message file. `utf-8-sig` transparently strips a BOM, and
    errors='replace' keeps a mis-encoded file (e.g. UTF-16 from PowerShell 5.1
    Out-File) from collapsing to "" and silently skipping the provenance gate."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except Exception:
        return ""


def _commit_message_text(command: str) -> str:
    """Best-effort recovery of the full commit message from the git command.

    Covers `-F <file>` / `--file <file>` / `--file=<file>` (the project's
    convention is `-F .git/COMMIT_MSG.txt`) and `-m` / `--message` /
    `--message=`, each including clustered short forms like `-am`.

    Returns "" when the message genuinely cannot be resolved -- an unreadable
    named file, or `-F -` (heredoc piped to stdin, which the hook cannot see).
    Callers must treat "" as "cannot verify" and WARN, because it fails CLOSED
    for the review-citation gate but OPEN for the provenance gate (an empty
    string doesn't start with "feat"). That asymmetry is why `main()` prints an
    explicit warning rather than relying on the empty value alone.
    """
    tokens = _tokens(command)

    for i, t in enumerate(tokens):
        if t.startswith("--file="):
            return _read_message_file(t.split("=", 1)[1])
        if (_is_short_opt(t, "F") or t == "--file") and i + 1 < len(tokens):
            path = tokens[i + 1]
            # `-F -` reads the message from stdin (heredoc). git succeeds; the
            # hook has no way to see it. Unresolvable, not empty-and-fine.
            return "" if path == "-" else _read_message_file(path)

    msgs = []
    for i, t in enumerate(tokens):
        if t.startswith("--message="):
            msgs.append(t.split("=", 1)[1])
        elif (_is_short_opt(t, "m") or t == "--message") and i + 1 < len(tokens):
            msgs.append(tokens[i + 1])
    if msgs:
        # git joins repeated -m blocks with a blank line
        return "\n\n".join(msgs)
    return ""


# Hardened 2026-08-15. The old check was a bare `Review = Opus reviewer`
# substring, which any commit body could satisfy by accident or habit. It now
# requires the reviewer's RESOLVED model in parens, an explicit verdict, and a
# blocking count -- i.e. the three facts you only have after actually reading a
# reviewer's output. This narrows lazy/accidental citations; it cannot stop a
# deliberately fabricated one (THIS hook cannot prove a subagent ran -- a
# SubagentStop hook could, and CLAUDE.md names that upgrade path as available
# but unbuilt). An honesty mechanism, not a guarantee -- see CLAUDE.md.
#   e.g. Review = Opus reviewer (Opus 5): SHIP, 0 blocking; ...
#
# Two subtleties, both found in review rather than by reading:
#   • the model group is `[^\n]+` (greedy, line-bounded), NOT `[^)\n]+` -- a
#     resolved MODEL: line can itself contain parens, e.g.
#     "(Opus 4.8 (1M context))", and Hard Rule #4 tells the author to copy that
#     line verbatim. The stricter class rejected a legitimate citation, which
#     would be an unexplainable false block.
#   • the verdict→count span uses `[\s\S]{0,120}?`, not `[^\n]*?` -- at 72-col
#     wrapping "SHIP,\n0 blocking" is as likely as "SHIP, 0 blocking", and a
#     newline-intolerant span made passing a lottery decided by line width.
#
# Tightened 2026-10-12 (audit C-M2 + owner decision on C-M3 / Open question 2):
#   • the citation must START a line -- it can no longer hide mid-sentence;
#   • the resolved model must name an Opus (`\bopus\b`) and must not be the
#     literal `<resolved model>` placeholder -- Hard Rule #4 says a non-Opus
#     MODEL line does not satisfy the rule, and this used to be honor-system;
#   • the FINAL verdict must be `SHIP, 0 blocking`. A lone FIX-FIRST no longer
#     counts (owner, 2026-10-12): the fix goes back to the reviewer for a
#     confirming round, so the author never certifies their own fix. That
#     also kills `SHIP, 4 blocking`. A body citing FIX-FIRST and then a SHIP
#     round still passes -- one qualifying line is enough.
#   The model group still allows nested parens ("Opus 4.8 (1M context)"),
#   but may not run across a `):` -- otherwise one line such as
#   "(Opus 5.5): FIX-FIRST, 1 blocking; fixed (self-verified): SHIP, 0
#   blocking" would self-certify a fix (confirming-round review, 2026-10-12).
#   `\s*,?\s*` still lets "SHIP,\n0 blocking" wrap at 72 columns.
_REVIEW_CITATION_RE = re.compile(
    r"^[ \t]*Review\s*=\s*Opus reviewer\s*\((?P<model>(?:(?!\)\s*:)[^\n])+)\)\s*:\s*"
    r"SHIP\b\s*(?:,\s*)?0\s+blocking\b",
    re.IGNORECASE | re.MULTILINE,
)
_OPUS_MODEL_RE = re.compile(r"\bopus\b", re.IGNORECASE)
# An honest fallback note -- "(Opus pin fell back to claude-sonnet-4-6)" --
# names Opus but says the review did NOT run on one. Reject any model text
# naming another family, so copying such a MODEL: line fails mechanically.
_NON_OPUS_FAMILY_RE = re.compile(r"\b(?:sonnet|haiku|fable)\b", re.IGNORECASE)

# Feature commits must state who designed and who built, so the plan/build/review
# split is auditable in git history forever rather than living only in a session
# transcript. "lead" is an ACCEPTED answer -- the point is a deliberate statement,
# not a forced handoff. Both are self-attested, same caveat as the review citation.
#   Design = planner (Opus 5): <verdict>      |  Design = lead -- <why no planner>
#   Build  = implementer (Sonnet 5)           |  Build  = lead -- <why no implementer>
# [^\S\n] = any whitespace except a newline (a pasted non-breaking space is
# fine); the trailer value must sit on the SAME line, so an empty `Build =`
# followed by more text does not pass.
_DESIGN_TRAILER_RE = re.compile(r"^[^\S\n]*Design[^\S\n]*=[^\S\n]*\S+", re.MULTILINE | re.IGNORECASE)
_BUILD_TRAILER_RE = re.compile(r"^[^\S\n]*Build[^\S\n]*=[^\S\n]*\S+", re.MULTILINE | re.IGNORECASE)
# `\s*` before the scope (audit C-M4): `feat (home): ...` used to skip the
# provenance check entirely.
_FEAT_COMMIT_RE = re.compile(r"^\s*feat\s*[(!:]", re.IGNORECASE)
# fix(/refactor(/perf( commits need a Build trailer only (owner decision
# 2026-10-15). Deliberately a SEPARATE predicate: hook_liveness_check.py scans
# recent history through _is_feature_commit/_missing_provenance_trailers, and
# widening those would retroactively flag every historical fix( commit.
_BUILD_ATTESTED_COMMIT_RE = re.compile(r"^\s*(?:fix|refactor|perf)\s*[(!:]", re.IGNORECASE)


def _has_review_citation(message: str) -> bool:
    for m in _REVIEW_CITATION_RE.finditer(message):
        model = m.group("model")
        if (_OPUS_MODEL_RE.search(model) and "<" not in model
                and not _NON_OPUS_FAMILY_RE.search(model)):
            return True
    return False


def _is_feature_commit(message: str) -> bool:
    return bool(_FEAT_COMMIT_RE.match(message.lstrip("﻿")))


def _is_build_attested_commit(message: str) -> bool:
    return bool(_BUILD_ATTESTED_COMMIT_RE.match(message.lstrip("﻿")))


def _missing_build_trailer(message: str) -> bool:
    return not _BUILD_TRAILER_RE.search(message)


def _missing_provenance_trailers(message: str) -> list[str]:
    missing = []
    if not _DESIGN_TRAILER_RE.search(message):
        missing.append("Design")
    if not _BUILD_TRAILER_RE.search(message):
        missing.append("Build")
    return missing


def _venv_candidates(root: str) -> tuple:
    return (
        os.path.join(root, ".venv", "Scripts", "python.exe"),  # Windows
        os.path.join(root, ".venv", "bin", "python"),          # POSIX
    )


def _find_python() -> str | None:
    """Locate the project .venv's python.

    Checks the current directory first (the fast path -- unchanged from
    before, zero extra cost when it hits). Falls back to the MAIN checkout's
    .venv via `git rev-parse --git-common-dir` when not found there.

    Why the fallback: `.venv/` is gitignored by design (venvs are never
    committed), so a git worktree -- used by this project's agent isolation
    and by ad-hoc verification checkouts -- structurally has no .venv of its
    own. But a worktree shares the exact same requirements-dev.txt as the
    main checkout, so borrowing its interpreter runs the real pinned suite,
    not a downgrade. Verified from an actual worktree, 2026-08-27.
    """
    for candidate in _venv_candidates(os.getcwd()):
        if os.path.isfile(candidate):
            return candidate

    try:
        r = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, timeout=5,
            encoding="utf-8", errors="replace",
        )
        if r.returncode == 0 and r.stdout.strip():
            main_root = os.path.dirname(os.path.abspath(r.stdout.strip()))
            for candidate in _venv_candidates(main_root):
                if os.path.isfile(candidate):
                    return candidate
    except Exception:
        pass

    return None


if __name__ == "__main__":
    main()

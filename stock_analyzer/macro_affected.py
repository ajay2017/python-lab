"""Gate module: the "Affected" wording on the Brief's macro cards, and how it is refreshed
after a stop breach recovers live (B2 chunk 2, MacroAff leg 2, docs/plans/b2-brief-news-pass.md).

THE BUG: at build, a definite stop breach on T counts as a sale (`act_sell_cover`), so the macro
Act card and the Review macro headline drop T from "Affected", the pre-event trim card bakes
"Not T: today's Act Today call already sells all of it." into its why, and an all-covered WATCH
bakes "every affected holding already has a sale". `act_today_view` later demotes a recovered
breach (the live price is back above the stop), but never touched those texts, so they kept
saying T is being sold.

THE FIX IS WORDING ONLY (owner Q2, 2026-11-26): a recovered name never becomes the pre-event
pick mid-day, so the target and the sizes never change here.

  affected_text(names)                         -> "A, B, C, D, E +N more"   (display cap)
  left_out_clause(n)                           -> "(N affected name(s) with ... not listed)"
  act_why(category, affected_all, dropped)     -> the Act macro card's why
  review_headline(head, affected_all, dropped) -> the Review macro item's headline
  refresh_after_recovery(items, resolved, view_cover) -> a new list; changed items are copies

The text builders were moved here from `daily_briefing` (build and view now share one wording).
At build `daily_briefing` stores `_affected_dropped` (the names left off the list) on the Act macro
card and the Review macro items, and on the pre-event trim card `_macro_why_base`,
`_macro_skipped` ([{ticker, reason, trim_shares}]) and `_macro_beside`; on an all-covered WATCH
`_macro_all_covered` ({exposure_pct, names, trim_shares}). `refresh_after_recovery` reads only
those keys, so a legacy Brief (keys absent) comes back unchanged.

THE RULES: only a name in `resolved` is touched. A resolved name is listed again only when the
view's own sell cover (`view_cover` = `act_sell_cover.sell_cover_summary(active, [])`, the
post-demotion Act bucket) has no entry for it: a restored sale of any size keeps it off the list,
exactly as at build. On the trim card a skipped name whose view cover still covers the trim keeps
(or re-states) the "sells ..." sentence; any other recovered name gets
`macro_trim_target.recovered_sentence`. The card is rewritten only when its why still starts with
the text the build produced (anything appended later, e.g. the U6 "also covers" sentence or a
folded news note, is kept); a reworded or merged card is left alone.

Pure: no streamlit, no I/O, inputs are never mutated. No `$` or `**` in any produced text.
"""
from __future__ import annotations

from stock_analyzer import act_sell_cover, macro_trim_target

AFFECTED_SHOWN = 5  # display cap only, not a decision threshold


def affected_text(names) -> str:
    """Comma-joined names, capped for display, with a "+N more" tail when cut."""
    names = list(names or [])
    out = ", ".join(names[:AFFECTED_SHOWN])
    if len(names) > AFFECTED_SHOWN:
        out += f" +{len(names) - AFFECTED_SHOWN} more"
    return out


def left_out_clause(n: int) -> str:
    """U6 clause naming how many affected names were left off a macro card."""
    if n == 1:
        return "(1 affected name with its own Act Today call not listed)"
    return f"({n} affected names with their own Act Today calls not listed)"


def _up(t) -> str:
    return str(t).upper()


def _remaining(affected_all, dropped) -> list:
    gone = {_up(t) for t in (dropped or [])}
    return [t for t in (affected_all or []) if _up(t) not in gone]


def act_why(category, affected_all, dropped) -> str:
    """The Act macro card's why: the affected names not in `dropped`, with the left-out clause."""
    remaining = _remaining(affected_all, dropped)
    if not remaining:
        return (f"{category} release today. "
                "Other affected names already carry today's own Act Today calls.")
    why = f"{category} release today. Affected: {affected_text(remaining)}."
    if len(remaining) < len(affected_all):
        why += " " + left_out_clause(len(affected_all) - len(remaining))
    return why


def review_headline(head, affected_all, dropped) -> str:
    """The Review macro item's headline (`head` = "<event> in Nd (<date>)")."""
    remaining = _remaining(affected_all, dropped)
    n_dropped = len(affected_all) - len(remaining)
    text = (affected_text(remaining) if remaining
            else "names already carrying their own Act Today calls")
    if remaining and n_dropped:
        text += " " + left_out_clause(n_dropped)
    return f"{head} · affected: {text}"


def _compose(base, sentences, beside) -> str:
    parts = list(sentences) + ([beside] if beside else [])
    return base + (" " + " ".join(parts) if parts else "")


def _is_str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _relist(it, resolved_up, view_cover, new):
    """Re-list resolved, unsold names in the card's affected text. Mutates the copy `new`."""
    dropped = it.get("_affected_dropped")
    affected_all = it.get("_affected_all")
    if not (_is_str_list(dropped) and dropped and _is_str_list(affected_all)):
        return
    back = {_up(t) for t in dropped
            if _up(t) in resolved_up and act_sell_cover.cover_for(view_cover, t) is None}
    if not back:
        return
    still = [t for t in dropped if _up(t) not in back]
    if it.get("kind") == "macro":
        new["_affected_dropped"] = still
        new["why"] = act_why(it.get("_event_category", "Economic"), affected_all, still)
        if it.get("reason"):
            new["reason"] = f"{it.get('directive', '')} {new['why']}".strip()
    elif isinstance(it.get("_headline_head"), str):
        new["_affected_dropped"] = still
        new["headline"] = review_headline(it["_headline_head"], affected_all, still)


def _rewrite_trim_why(it, resolved_up, view_cover, new):
    """The pre-event trim card: the passed-over name whose breach recovered no longer reads as
    sold. The pick (target, shares) is untouched."""
    action = it.get("action")
    skipped = it.get("_macro_skipped")
    base = it.get("_macro_why_base")
    why = it.get("why")
    if not (isinstance(action, dict) and action.get("type") == "PROTECTIVE_TRIM"
            and isinstance(skipped, list) and skipped and isinstance(base, str)
            and isinstance(why, str)):
        return
    entries = [e for e in skipped if isinstance(e, dict) and isinstance(e.get("ticker"), str)]
    if len(entries) != len(skipped):
        return
    beside = it.get("_macro_beside")
    beside = beside if isinstance(beside, str) else ""
    built = _compose(base, [macro_trim_target.skipped_sentence(e["ticker"], e.get("reason"))
                            for e in entries], beside)
    if not why.startswith(built):
        return                                  # reworded / merged since the build: leave it
    target = str(action.get("trim_ticker") or "")
    sentences = []
    for e in entries:
        if _up(e["ticker"]) not in resolved_up:
            sentences.append(macro_trim_target.skipped_sentence(e["ticker"], e.get("reason")))
            continue
        entry = act_sell_cover.cover_for(view_cover, e["ticker"])
        if act_sell_cover.cover_state(entry, e.get("trim_shares")) == act_sell_cover.STATE_COVERED:
            reason = (macro_trim_target.REASON_EXIT
                      if isinstance(entry, dict) and entry.get("exit") is True
                      else macro_trim_target.REASON_COVERS)
            sentences.append(macro_trim_target.skipped_sentence(e["ticker"], reason))
        else:
            sentences.append(macro_trim_target.recovered_sentence(e["ticker"], target))
    rebuilt = _compose(base, sentences, beside)
    if rebuilt != built:
        new["why"] = rebuilt + why[len(built):]


def _rewrite_all_covered(it, resolved_up, view_cover, new):
    """The all-covered WATCH: name the recovered holdings the Act sale no longer covers."""
    ac = it.get("_macro_all_covered")
    action = it.get("action")
    if not (isinstance(ac, dict) and isinstance(action, dict) and action.get("type") == "WATCH"):
        return
    exposure, names, sizes = ac.get("exposure_pct"), ac.get("names"), ac.get("trim_shares")
    if (isinstance(exposure, bool) or not isinstance(exposure, (int, float))
            or not _is_str_list(names) or not names):
        return
    sizes = sizes if isinstance(sizes, dict) else {}
    if it.get("why") != macro_trim_target.all_covered_why(exposure, affected_text(names)):
        return
    # Only a name the pick sized (`sizes`) was ever counted as covered by a sale; a name left
    # out on purpose (`macro_exclude`) is not in `sizes`, so it is never "no longer covered"
    # (MacroExcludedNamedUncovered).
    gone = [t for t in names if _up(t) in resolved_up and _up(t) in sizes
            and act_sell_cover.cover_state(
                act_sell_cover.cover_for(view_cover, t), sizes.get(_up(t))
            ) != act_sell_cover.STATE_COVERED]
    if gone:
        new["why"] = macro_trim_target.all_covered_after_recovery_why(
            exposure, affected_text(names), gone)


def refresh_after_recovery(items, resolved, view_cover) -> list:
    """`items` (an Act or Aware bucket of the view) with the macro wording re-read against the
    recovered breaches. `resolved` = the view's demoted breach items; `view_cover` =
    `act_sell_cover.sell_cover_summary(<the post-demotion Act bucket>, [])`. A new list; an
    item that changes is a copy. Nothing resolved, or an unreadable cover: the items as they
    were."""
    out = list(items or [])
    if not isinstance(view_cover, dict):
        return out
    resolved_up = {_up(i.get("ticker")) for i in (resolved or [])
                   if isinstance(i, dict) and str(i.get("ticker") or "").strip()}
    if not resolved_up:
        return out
    for k, it in enumerate(out):
        if not isinstance(it, dict):
            continue
        new = dict(it)
        _relist(it, resolved_up, view_cover, new)
        _rewrite_trim_why(it, resolved_up, view_cover, new)
        _rewrite_all_covered(it, resolved_up, view_cover, new)
        if new != it:
            out[k] = new
    return out

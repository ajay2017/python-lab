"""ClusterWeightUncapped C4c: the pair line states TODAY's add pause for both names.

Home publishes the two add-pause maps Grow Today checked (G-25 cluster, G-26 pair) as
`_corr_add_blocks_cache`; `cluster_watch.add_blocks_from_cache` reads it (today's ET day and the
current portfolio epoch only) and `cluster_watch.pair_line(t1, t2, view)` states, per name, whether
Grow Today pauses adds on it today and why, replacing the C4a / C4b rule text. Also pins the C4b
reviewer carries (the Home G-25 banner says "No trim on these pairs", the G-25 ledger reason says
"No trim on this cluster", the Signals subheader covers the unconfirmed sample, the User Guide
sentences), and the round-2 fixes (several G-26 partners, an entry with no partners, the add-gate
order, the cache cleared at the start of the Home build).

No app.py import: AST / text only.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pandas as pd
import pytest

from stock_analyzer import cluster_add_gate, cluster_watch, coord_freshness, home_currency, pair_add_gate
from stock_analyzer.budget_view import HOME_NOT_LOADED_WHY
from stock_analyzer.constants import CORR_DANGER_PAIRS_THRESHOLD, CORR_MIN_OBS_TRUSTED
from tests._ast_cache import shared_tree

ROOT = pathlib.Path(__file__).resolve().parent.parent
_APP_PY = ROOT / "app.py"
D = CORR_DANGER_PAIRS_THRESHOLD
N = CORR_MIN_OBS_TRUSTED
HEAD = "No trim on this pair: the app sells on stops, Sell calls and caps, not on correlation alone."
TAIL = "Buys into their group follow the group cap on 🏠 Home."
DIDNT = ("No trim on this pair. No add decision for AAA or BBB today: the correlation pause check "
         "didn't complete. " + TAIL)
DAY = "2026-12-21"


def _view(cluster=None, pair=None):
    return {"state": "ok", "cluster": cluster, "pair": pair}


def _pe(partners, sample="trusted", n_obs=None, max_corr=0.9):
    e = {"partners": [{"partner": p, "corr": 0.9, "trim_call": "named", "weaker": None}
                      for p in partners], "max_corr": max_corr, "sample": sample}
    if n_obs is not None:
        e["n_obs"] = n_obs
    return e


def _ce(partners, sample="trusted", n_obs=None):
    e = {"partners": [(p, 0.7) for p in partners], "max_new_corr": 0.7, "cluster_tickers": [],
         "tier": "warning", "combined_weight_pct": 10.0, "baseline_scan_date": "2026-12-01",
         "sample": sample}
    if n_obs is not None:
        e["n_obs"] = n_obs
    return e


def _line(view, t1="AAA", t2="BBB"):
    return cluster_watch.pair_line(t1, t2, view)


def _add(view, t1="AAA", t2="BBB"):
    """The add part of the line (between the verdict sentence and the group tail)."""
    text = _line(view, t1, t2)
    assert text.startswith(HEAD + " ") and text.endswith(" " + TAIL), text
    return text[len(HEAD) + 1: -len(TAIL) - 1]


# ═════════════════ 1. add_blocks_cache_entry / add_blocks_from_cache ═════════════════════
def test_cache_entry_shape():
    cm, pm = {"AAA": _ce(["BBB"])}, {}
    e = cluster_watch.add_blocks_cache_entry(cm, pm, day=pd.Timestamp("2026-12-21").date(), epoch=4)
    assert e == {"day": DAY, "epoch": 4, "cluster": cm, "pair": pm}
    assert e["cluster"] is cm and e["pair"] is pm              # the same objects Grow Today checked


def test_cache_entry_keeps_none_maps_and_never_raises():
    e = cluster_watch.add_blocks_cache_entry(None, None, day=pd.Timestamp("2026-12-21").date(), epoch=1)
    assert e["cluster"] is None and e["pair"] is None
    junk = cluster_watch.add_blocks_cache_entry({}, {}, day=object(), epoch=1)
    assert junk["day"] is None and junk["cluster"] == {} and junk["pair"] == {}


def test_from_cache_matching_day_and_epoch_is_ok():
    cm, pm = {"AAA": _ce(["BBB"])}, None
    e = cluster_watch.add_blocks_cache_entry(cm, pm, day=pd.Timestamp(DAY).date(), epoch=3)
    v = cluster_watch.add_blocks_from_cache(e, pd.Timestamp(DAY).date(), 3)
    assert v == {"state": "ok", "cluster": cm, "pair": None}


def test_from_cache_wrong_day_epoch_none_or_junk_is_unread_with_the_home_reason():
    e = cluster_watch.add_blocks_cache_entry({}, {}, day=pd.Timestamp(DAY).date(), epoch=3)
    want = {"state": "unread", "reason": HOME_NOT_LOADED_WHY}
    today = pd.Timestamp(DAY).date()
    assert cluster_watch.add_blocks_from_cache(e, pd.Timestamp("2026-12-22").date(), 3) == want
    assert cluster_watch.add_blocks_from_cache(e, today, 4) == want
    assert cluster_watch.add_blocks_from_cache(e, today, None) == want
    e_none_epoch = dict(e, epoch=None)
    assert cluster_watch.add_blocks_from_cache(e_none_epoch, today, None) == want
    for junk in (None, [], "x", 5, {"day": DAY}, {"epoch": 3}):
        assert cluster_watch.add_blocks_from_cache(junk, today, 3) == want
    assert cluster_watch.add_blocks_from_cache(e, object(), 3) == want


def test_from_cache_reads_a_tz_aware_clock_in_new_york():
    from datetime import datetime, timezone
    e = cluster_watch.add_blocks_cache_entry({}, {}, day=pd.Timestamp(DAY).date(), epoch=1)
    late_utc = datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)     # 21:00 ET on 12-21
    assert cluster_watch.add_blocks_from_cache(e, late_utc, 1)["state"] == "ok"


# ═════════════════ 2. pair_line exact strings ═══════════════════════════════════════════
def test_unread_view_is_one_sentence_for_both_names():
    view = {"state": "unread", "reason": HOME_NOT_LOADED_WHY}
    assert _line(view) == (
        HEAD + " No add decision for AAA or BBB today: today's Grow Today list isn't loaded — open "
        "🏠 Home first. " + TAIL)
    # a reason with its own full stop gets no second one
    assert "first.." not in _line({"state": "unread", "reason": "list couldn't be built."})


def test_g26_firm_on_both_names_is_one_sentence():
    pm = {"AAA": _pe(["BBB"]), "BBB": _pe(["AAA"])}
    assert _add(_view({}, pm)) == (
        f"Adds on AAA and BBB are paused while the pair stays at or above {D:.2f} and you hold both.")


def test_g26_firm_on_one_name_only_gives_two_sentences():
    pm = {"AAA": _pe(["BBB"])}
    assert _add(_view({}, pm)) == (
        f"Adds on AAA are paused while the pair stays at or above {D:.2f} and you hold both. "
        "Adds on BBB aren't paused by correlation today.")


def test_g26_entry_on_a_different_partner_names_that_partner_not_the_pair():
    pm = {"AAA": _pe(["ZZZ"])}
    assert _add(_view({}, pm)) == (
        f"Adds on AAA are paused while AAA and ZZZ stay at or above {D:.2f} and you hold both. "
        "Adds on BBB aren't paused by correlation today.")


def test_g26_several_partners_say_any_one_pair_keeps_the_pause_not_all_together():
    pm = {"AAA": _pe(["ZZZ", "BBB"])}
    assert _add(_view({}, pm)) == (
        f"Adds on AAA are paused while AAA stays at or above {D:.2f} with BBB or ZZZ and you hold "
        "both names of that pair. Adds on BBB aren't paused by correlation today.")
    # the card's own other name is not among the partners: it is not named either
    pm2 = {"AAA": _pe(["CCC", "ZZZ"])}
    assert _add(_view({}, pm2)).startswith(
        f"Adds on AAA are paused while AAA stays at or above {D:.2f} with CCC or ZZZ and you hold "
        "both names of that pair.")
    pm3 = {"AAA": _pe(["BBB", "CCC", "ZZZ"])}
    assert f"stays at or above {D:.2f} with BBB, CCC or ZZZ and" in _add(_view({}, pm3))
    for text in (_add(_view({}, pm)), _add(_view({}, pm2)), _add(_view({}, pm3))):
        assert " stay at or above" not in text and "you hold all" not in text, text


@pytest.mark.parametrize("entry_partners", [[], None])
def test_an_entry_with_no_partners_names_the_cards_other_ticker(entry_partners):
    def mk(builder, sample="trusted", n_obs=None):
        e = builder([], sample, n_obs)
        if entry_partners is None:
            e.pop("partners")
        return e
    cm = {"AAA": mk(_ce)}
    assert _add(_view(cm, {})) == (
        "Adds on AAA are paused until you review the new link between AAA and BBB in "
        "🧬 Structural Scan. Adds on BBB aren't paused by correlation today.")
    cmt = {"AAA": mk(_ce, "thin", 12)}
    assert _add(_view(cmt, {})) == (
        "Adds on AAA are paused until the new link between AAA and BBB can be measured "
        f"(12 shared daily returns, {N} needed). Adds on BBB aren't paused by correlation today.")
    pm = {"AAA": mk(_pe)}
    assert _add(_view({}, pm)) == (
        f"Adds on AAA are paused while the pair stays at or above {D:.2f} and you hold both. "
        "Adds on BBB aren't paused by correlation today.")
    pmt = {"AAA": mk(_pe, "thin", 12)}
    assert "the correlation between AAA and BBB can be measured" in _add(_view({}, pmt))
    for v in (_view(cm, {}), _view(cmt, {}), _view({}, pm), _view({}, pmt)):
        assert "new links among" not in _line(v), _line(v)


def test_g26_thin_with_and_without_n_obs():
    pm = {"AAA": _pe(["BBB"], "thin", 12), "BBB": _pe(["AAA"], "thin", 12)}
    assert _add(_view({}, pm)) == (
        f"Adds on AAA and BBB are paused until the correlation between AAA and BBB can be measured "
        f"(12 shared daily returns, {N} needed).")
    pm2 = {"AAA": _pe(["BBB"], "thin"), "BBB": _pe(["AAA"], "thin")}
    assert _add(_view({}, pm2)) == (
        "Adds on AAA and BBB are paused until the correlation between AAA and BBB can be measured.")
    pm3 = {"AAA": _pe(["BBB"], "thin", 1), "BBB": _pe(["AAA"], "thin", 1)}
    assert "(1 shared daily return, " in _add(_view({}, pm3))
    pm4 = {"AAA": _pe(["BBB"], "thin", True), "BBB": _pe(["AAA"], "thin", True)}   # a bool is no count
    assert "shared daily" not in _add(_view({}, pm4))


def test_g25_firm_on_both_names_one_sentence_with_the_link_named():
    cm = {"AAA": _ce(["BBB"]), "BBB": _ce(["AAA"])}
    assert _add(_view(cm, {})) == (
        "Adds on AAA and BBB are paused until you review the new link between AAA and BBB in "
        "🧬 Structural Scan.")


def test_g25_firm_on_one_name_only_gives_two_sentences():
    cm = {"AAA": _ce(["BBB"])}
    assert _add(_view(cm, {})) == (
        "Adds on AAA are paused until you review the new link between AAA and BBB in "
        "🧬 Structural Scan. Adds on BBB aren't paused by correlation today.")


def test_g25_several_partners_are_all_named_sorted():
    cm = {"AAA": _ce(["ZZZ", "BBB"])}
    assert _add(_view(cm, {})).startswith(
        "Adds on AAA are paused until you review the new links among AAA, BBB and ZZZ in "
        "🧬 Structural Scan.")


def test_g25_thin_names_the_link_and_the_count():
    cm = {"AAA": _ce(["BBB"], "thin", 12), "BBB": _ce(["AAA"], "thin", 12)}
    assert _add(_view(cm, {})) == (
        f"Adds on AAA and BBB are paused until the new link between AAA and BBB can be measured "
        f"(12 shared daily returns, {N} needed).")


def test_a_map_that_could_not_be_built_holds_the_add():
    held = "held until the correlation check can run"
    assert _add(_view(None, {})) == f"Adds on AAA and BBB are {held}."
    assert _add(_view({}, None)) == f"Adds on AAA and BBB are {held}."
    assert _add(_view(None, None)) == f"Adds on AAA and BBB are {held}."


def test_a_firm_pause_on_one_map_beats_an_unread_other_map():
    pm = {"AAA": _pe(["BBB"])}
    assert _add(_view(None, pm)) == (
        f"Adds on AAA are paused while the pair stays at or above {D:.2f} and you hold both. "
        "Adds on BBB are held until the correlation check can run.")


def test_both_maps_clean_says_not_paused():
    assert _add(_view({}, {})) == "Adds on AAA and BBB aren't paused by correlation today."


def test_g26_beats_g25_for_the_same_name():
    pm, cm = {"AAA": _pe(["BBB"]), "BBB": _pe(["AAA"])}, {"AAA": _ce(["BBB"]), "BBB": _ce(["AAA"])}
    assert _add(_view(cm, pm)) == (
        f"Adds on AAA and BBB are paused while the pair stays at or above {D:.2f} and you hold both.")


def test_a_firm_cluster_entry_beats_a_thin_pair_entry_like_the_briefing():
    # daily_briefing gates on the firm G-26 then the firm G-25 and only then reads a thin entry
    pm = {"AAA": _pe(["BBB"], "thin", 12)}
    cm = {"AAA": _ce(["BBB"])}
    assert _add(_view(cm, pm)).startswith(
        "Adds on AAA are paused until you review the new link between AAA and BBB in 🧬 Structural Scan.")


def test_ticker_case_is_normalised():
    pm = {"AAA": _pe(["BBB"]), "BBB": _pe(["AAA"])}
    assert _add(_view({}, pm), "aaa", "bbb").startswith("Adds on AAA and BBB are paused")


def test_malformed_entries_or_views_read_as_the_didnt_complete_line():
    assert _line(_view({}, {"AAA": "oops"})) == DIDNT
    assert _line(_view({"AAA": ["x"]}, {})) == DIDNT
    assert _line(_view("junk", {})) == DIDNT
    assert _line(None) == DIDNT
    assert _line("junk") == DIDNT
    assert _line({"state": "ok"}) == DIDNT                       # a view with no maps at all
    assert cluster_watch.pair_line(None, None, _view({}, {})) == (
        "No trim on this pair. No add decision for either name today: the correlation pause check "
        "didn't complete. " + TAIL)


def test_every_line_is_golden_rule_clean():
    views = [
        {"state": "unread", "reason": HOME_NOT_LOADED_WHY},
        _view({}, {"AAA": _pe(["BBB"]), "BBB": _pe(["AAA"])}),
        _view({"AAA": _ce(["BBB"])}, {}),
        _view({"AAA": _ce(["BBB"], "thin", 5)}, {"BBB": _pe(["AAA"], "thin", 5)}),
        _view(None, {}), _view({}, {}), None, _view({}, {"AAA": 1}),
    ]
    for v in views:
        text = _line(v)
        assert text.startswith("No trim on this pair"), text
        for bad in ("while it is a new link", "Below ", "consider", "Consider", "$", "may ",
                    "awareness", "informational", "your call", "judgment", "pair itself"):
            assert bad not in text, (bad, text)


def test_threshold_and_need_come_from_the_constants(monkeypatch):
    monkeypatch.setattr(cluster_watch, "CORR_DANGER_PAIRS_THRESHOLD", 0.85)
    monkeypatch.setattr(cluster_watch, "CORR_MIN_OBS_TRUSTED", 25)
    pm = {"AAA": _pe(["BBB"]), "BBB": _pe(["AAA"])}
    assert "at or above 0.85 " in _add(_view({}, pm))
    thin = {"AAA": _pe(["BBB"], "thin", 9), "BBB": _pe(["AAA"], "thin", 9)}
    assert "(9 shared daily returns, 25 needed)" in _add(_view({}, thin))


# ═════════════════ 3. parity with the REAL gate maps ═══════════════════════════════════
def _corr_df(tickers, pairs):
    df = pd.DataFrame(0.0, index=tickers, columns=tickers)
    for t in tickers:
        df.loc[t, t] = 1.0
    for (a, b), c in pairs.items():
        df.loc[a, b] = c
        df.loc[b, a] = c
    return df


def _real_maps(coverage):
    tickers = ["AAA", "BBB", "CCC", "DDD", "EEE"]
    held = list(tickers)
    # AAA-BBB a standing danger pair; CCC-DDD (and AAA-CCC) a new cluster link since the last scan
    corr = _corr_df(tickers, {("AAA", "BBB"): 0.9, ("CCC", "DDD"): 0.7, ("AAA", "CCC"): 0.7})
    risk_pairs = [{"t1": "AAA", "t2": "BBB", "corr": 0.9, "level": "danger"}]
    new_clusters = [{"tickers": ["AAA", "CCC", "DDD"], "new_pairs": [["CCC", "DDD"], ["AAA", "CCC"]],
                     "tier": "warning", "combined_weight_pct": 12.0}]
    pm = pair_add_gate.add_block_map(corr, risk_pairs, None, held, coverage)
    cm = cluster_add_gate.add_block_map(new_clusters, corr, held, "2026-12-01", coverage)
    return cm, pm


def _briefing_gate(t, cm, pm):
    """daily_briefing's gate precedence for a held name: G-26 firm, then G-25 firm, then (thin) the
    unmeasured hold, then none."""
    def thin(e):
        return isinstance(e, dict) and e.get("sample") == "thin"
    if pm is not None and t in pm and not thin(pm[t]):
        return "G-26"
    if cm is not None and t in cm and not thin(cm[t]):
        return "G-25"
    if (pm is not None and t in pm) or (cm is not None and t in cm):
        return "thin"
    return None


@pytest.mark.parametrize("coverage", [None, {"n_obs": 80}, {"n_obs": 12}])
def test_pair_line_pauses_exactly_the_names_the_briefing_pauses(coverage):
    cm, pm = _real_maps(coverage)
    assert pm and cm                                              # both gates fired on the fixture
    view = _view(cm, pm)
    for t in ("AAA", "BBB", "CCC", "DDD"):
        gate = _briefing_gate(t, cm, pm)
        assert gate is not None
        line = _line(view, t, "EEE")
        assert f"Adds on {t} are paused" in line, (t, gate, line)
        assert "Adds on EEE aren't paused by correlation today." in line, line
        if gate == "G-26":
            assert " while " in line.split(f"Adds on {t} are paused", 1)[1].split(".")[0]
        elif gate == "G-25":
            assert "new link" in line


def test_the_pair_line_follows_g26_before_g25_on_the_real_maps():
    cm, pm = _real_maps(None)
    assert _briefing_gate("AAA", cm, pm) == "G-26"
    assert _briefing_gate("CCC", cm, pm) == "G-25"
    aaa = _line(_view(cm, pm), "AAA", "CCC")
    assert f"Adds on AAA are paused while" in aaa and "Adds on CCC are paused until you review" in aaa


def test_thin_real_maps_read_as_paused_until_measured_with_the_book_wide_count():
    cm, pm = _real_maps({"n_obs": 12})
    line = _line(_view(cm, pm), "AAA", "BBB")
    assert "can be measured (12 shared daily returns, " in line


# ═════════════════ 4. wiring (AST / text on app.py) ═════════════════════════════════════
def _app():
    return shared_tree(_APP_PY), _APP_PY.read_text(encoding="utf-8-sig")


def test_home_publishes_the_maps_beside_the_structural_alert_cache():
    _, src = _app()
    anchor = 'st.session_state["_structural_alert_cache"] = _struct_new_clusters'
    assert src.count(anchor) == 1
    i = src.index(anchor)
    seg = src[i: i + 700]
    assert 'st.session_state["_corr_add_blocks_cache"] = cluster_watch.add_blocks_cache_entry(' in seg
    assert "_cluster_add_blocks, _pair_add_blocks," in seg
    assert "day=_sig_now.date(), epoch=_coord_epoch())" in seg
    assert 'except Exception:\n        st.session_state["_corr_add_blocks_cache"] = None' in seg
    assert src.count('st.session_state["_corr_add_blocks_cache"] = cluster_watch.add_blocks_cache_entry(') == 1


def test_every_trade_and_outage_none_site_clears_the_map_cache_too():
    _, src = _app()
    lines = src.splitlines()
    # the trade / outage republishers stamp right after clearing (Home's own memo publish doesn't)
    none_sites = [i for i, ln in enumerate(lines)
                  if ln.strip() == 'st.session_state["_group_cap_cache"] = None'
                  and any("_stamp_coord([" in nx for nx in lines[i + 1: i + 7])]
    assert len(none_sites) == 3
    for i in none_sites:
        window = "\n".join(lines[i: i + 4])
        assert 'st.session_state["_corr_add_blocks_cache"] = None' in window, window
    stamps = re.findall(r'_stamp_coord\(\[[^\]]*"_group_cap_cache"[^\]]*\]\)', src)
    assert len(stamps) == 3
    for st_ in stamps:
        assert '"_corr_add_blocks_cache"' in st_, st_


def test_the_map_cache_is_never_recomputed_on_the_trade_paths():
    _, src = _app()
    # the start-of-build clear + publish (+ its except) + the 3 trade / outage None sites
    assert src.count('st.session_state["_corr_add_blocks_cache"] = ') == 6


def test_both_pair_line_callers_pass_the_view_read_from_the_cache():
    tree, src = _app()
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "pair_line" and isinstance(n.func.value, ast.Name)
             and n.func.value.id == "cluster_watch"]
    assert len(calls) == 2
    for c in calls:
        assert len(c.args) == 3 and not c.keywords, ast.unparse(c)
        assert ast.unparse(c.args[2]) == "_ra_add_view" or ast.unparse(c.args[2]) == "_sg_add_view"
    assert sorted(ast.unparse(c.args[0]) + "," + ast.unparse(c.args[1]) for c in calls) == [
        "rec['t1'],rec['t2']", "rp['t1'],rp['t2']"]
    for name in ("_ra_add_view", "_sg_add_view"):
        assert src.count(f"{name} = cluster_watch.add_blocks_from_cache(") == 1
    assert src.count('_get_or_offline(st.session_state, "_corr_add_blocks_cache"), _today_et(), '
                     "_coord_epoch())") == 2
    assert "pair_line(rp[\"level\"])" not in src and 'pair_line("danger")' not in src


def test_the_view_is_computed_once_before_the_risk_pairs_loop():
    _, src = _app()
    i = src.index("_ra_add_view = cluster_watch.add_blocks_from_cache(")
    j = src.index("for rp in risk_pairs:", i)
    assert 0 < j - i < 600
    k = src.index("_sg_add_view = cluster_watch.add_blocks_from_cache(")
    assert k < src.index("cluster_watch.pair_line(rec[\"t1\"]", k)


def test_the_cache_is_only_read_through_get_or_offline():
    _, src = _app()
    for ln in src.splitlines():
        code = ln.split("#")[0]
        if "_corr_add_blocks_cache" not in code:
            continue
        assert (code.strip().startswith('st.session_state["_corr_add_blocks_cache"] = ')
                or "_stamp_coord([" in code or '"_corr_add_blocks_cache"), ' in code
                or code.strip().endswith('"_corr_add_blocks_cache"])')), ln
        assert '.get("_corr_add_blocks_cache"' not in code and "in st.session_state" not in code


# ═════════════════ 5. the coordination registry ═════════════════════════════════════════
def test_the_map_cache_is_registered_as_a_home_gate_cache_read_by_ra_and_aa():
    ent = coord_freshness.PORTFOLIO_DEPENDENT_KEYS["_corr_add_blocks_cache"]
    assert ent["producer"] == "home" and ent["tier"] == coord_freshness.TIER_GATE
    assert ent["why"] == ("the G-25 / G-26 add-pause maps Grow Today checked (and the holdings left "
                          "out of the correlation read); 🔗 Risk Analysis and 📡 Signals pair lines "
                          "and 🏆 Health's Diversification line state today's pause from it")
    assert "ph" not in coord_freshness.SURFACE_KEYS or \
        "_corr_add_blocks_cache" not in coord_freshness.SURFACE_KEYS["ph"]   # Health publishes nothing
    assert coord_freshness._DIMENSION_LABELS["_corr_add_blocks_cache"] == "correlation add pauses"
    for suffix in ("ra", "aa"):
        assert "_corr_add_blocks_cache" in coord_freshness.SURFACE_KEYS[suffix], suffix
    for suffix, keys in coord_freshness.SURFACE_KEYS.items():
        if suffix not in ("ra", "aa"):
            assert "_corr_add_blocks_cache" not in keys, suffix
    assert "_corr_add_blocks_cache" in coord_freshness.keys_for_producer("home")


def test_the_map_cache_expires_with_home_and_is_a_sentinel_key():
    assert "_corr_add_blocks_cache" in home_currency.expiry_keys()
    src = (ROOT / "scripts" / "check_antipatterns.py").read_text(encoding="utf-8")
    assert '"_corr_add_blocks_cache"' in src


def test_cluster_watch_stays_a_gate_file():
    import sys
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import pre_tool_checks as p
    assert "stock_analyzer/cluster_watch.py" in p._GATE_FILES


# ═════════════════ 6. the C4b reviewer carries ══════════════════════════════════════════
def test_home_g25_banner_states_the_call():
    _, src = _app()
    assert "No trim is being recommended; existing concentration gates " not in src
    assert ('"🧬 Structural Scan. No trim on these pairs; the sector and single-name caps are "\n'
            '                "unaffected."') in src
    assert "No trim on this pair; the sector" not in src


def test_g25_ledger_reason_says_no_trim_on_this_cluster():
    text = pathlib.Path(ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    assert "No trim is being recommended" not in text
    assert '"until you review the cluster. No trim on this cluster."' in text
    assert '"until you review the cluster. No trim on this pair."' not in text
    assert 300 >= len(
        "New correlation pairing with AAA(+0.70), BBB(+0.70), CCC(+0.70) since your last Structural "
        "Scan (2026-12-01) — add paused until you review the cluster. No trim on this cluster.")


def test_signals_subheader_covers_the_unconfirmed_sample():
    _, src = _app()
    assert 'st.subheader("Correlated pairs — sample too thin or unconfirmed")' in src
    assert 'st.subheader("Correlated pairs — sample too thin")' not in src
    guide = src[src.index('elif page == "📖 User Guide":'):]
    assert "**Correlated pairs — sample too thin or unconfirmed**" in guide
    assert "**Correlated pairs — sample too thin**" not in guide


def test_user_guide_sentences():
    _, src = _app()
    guide = src[src.index('elif page == "📖 User Guide":'):]
    assert "It fires off the pair's own correlation, whether or not 📡 Signals shows the pair's card" in guide
    assert "a data outage that hides the trim card" not in guide
    assert ("Still pure suppression: the app never trims either name of the pair, and the hard caps "
            "are untouched.") in guide
    assert "Still pure suppression: no trim on this pair" not in guide
    assert "no trim is recommended" not in guide
    assert "The app never trims either name of such a pair; Grow Today pauses adds on both." in guide
    assert "No trim on this pair: Grow Today pauses adds on both names" not in guide
    assert "the Daily Brief keeps add-to-winner suggestions on both names paused" not in guide
    assert "A greyed card the correlated-group cap would also hold says so: " in guide
    assert "'Also held when the trend lifts: …'." in guide
    assert ("Each correlated-pair line on 🔗 Risk Analysis and each danger-pair card on 📡 Signals "
            "(not the thin-sample section) states today's add decision for both names: paused (by the "
            "standing pair gate, or by a new link since your last Structural Scan), paused until the "
            "link can be measured, held until the correlation check can run, not paused by "
            "correlation, or no add decision until 🏠 Home has loaded today.") in guide


# ═════════════════ 7. round 2: the add-gate order, the cache cleared at the start of the build ═══
def test_daily_briefing_gates_g26_then_g25_then_unmeasured_then_unread():
    """The pair line states the add decision in the briefing's own order; a reorder there must fail here."""
    text = (ROOT / "stock_analyzer" / "daily_briefing.py").read_text(encoding="utf-8")
    g26 = ("if pair_add_blocks is not None and _tu in pair_add_blocks and "
           "not _is_thin(pair_add_blocks[_tu]):")
    g25 = ("if cluster_add_blocks is not None and _tu in cluster_add_blocks and "
           "not _is_thin(cluster_add_blocks[_tu]):")
    unmeasured = "if _corr_unmeasured(_tu) is not None:"
    unread = "if corr_add_unread.decide(pair_add_blocks, cluster_add_blocks, corr_gate_wired) is not None:"
    for needle in (g26, g25, unmeasured, unread):
        assert text.count(needle) == 1, needle
    assert text.index(g26) < text.index(g25) < text.index(unmeasured) < text.index(unread)
    # the returned gate ids follow the same order
    seg = text[text.index(g26): text.index(unread) + 300]
    assert (seg.index('return "G-26"') < seg.index('return "G-25"')
            < seg.index('return "CORR_UNMEASURED"') < seg.index('return "CORR_UNREAD"'))


def test_home_clears_the_map_cache_before_the_hit_miss_decision_and_the_publish():
    _, src = _app()
    clear = 'st.session_state["_corr_add_blocks_cache"] = None\n    _synth_cache = st.session_state.get("_home_synth_cache")'
    assert src.replace("\r\n", "\n").count(clear) == 1
    s2 = src.replace("\r\n", "\n")
    i = s2.index(clear)
    # before the map build (MISS) and the memo restore (HIT), and before the publish
    assert i < s2.index("_cluster_add_blocks = cluster_add_gate.add_block_map(")
    assert i < s2.index('_cluster_add_blocks  = _b.get("_cluster_add_blocks")')
    assert i < s2.index('st.session_state["_corr_add_blocks_cache"] = cluster_watch.add_blocks_cache_entry(')

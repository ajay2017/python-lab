"""The per-run price cross-check reader a buy-building surface hands to Grow Today
(XcheckGrowTodaySize C1, docs/plans/xcheck-buy-hold.md; the rules are `price_dispute_hold`'s).

`make_reader` wraps ONE injected cross-check callable (`data.crosscheck_prices` /
`orchestrator.crosscheck_batch` shape: ``crosscheck(list_of_tickers) -> {T: row}``, ``{}`` when
nothing could be checked) and ONE injected clock, and gives the caller:

* ``prefetch(tickers)``  one ``crosscheck(list)`` call for the names not yet read (the normal
                         case: the names Grow Today would pick if nothing were disputed);
* ``state(ticker)``      that name's `price_dispute_hold.ticker_input` result (DISPUTED / AGREE /
                         UNCHECKED), memoised for the run; a name never read costs one
                         ``crosscheck([ticker])`` call (a refill after a dispute);
* ``disputed()``         the sorted tickers read as DISPUTED (a memo signature signs only this
                         set, so an agree / unchecked flap never rebuilds the brief).

Rules (the F-385 ones, reused, never copied):

* ``paused`` True (the validator is degraded) reads every name UNCHECKED with ZERO calls;
* an exception in the callable reads the names it was asked for UNCHECKED (memoised, never
  retried inside the run): an unreadable check is the "couldn't be checked" note, never a hold
  and never a pass;
* a DISPUTED name logs `price_dispute_hold.log_line` once per run when a ``log`` callable is given.

Pure apart from the injected callables: no I/O of its own, no clock of its own, no streamlit.
Never raises. Nothing wires it in C1: `build_daily_briefing(price_check_for=None)` is byte-identical.
"""
from __future__ import annotations

from stock_analyzer import price_dispute_hold as _pdh


def _name(ticker) -> str:
    """The memo key: stripped upper-case, "" when unusable."""
    return ticker.strip().upper() if isinstance(ticker, str) else ""


class PriceCheckReader:
    """One run's price cross-check reads. Build it with `make_reader`."""

    def __init__(self, crosscheck, now, paused, log=None):
        self._crosscheck = crosscheck
        self._now = now
        self._paused = bool(paused)
        self._log = log
        self._states: dict = {}
        self._logged: set = set()

    def _measured_at(self):
        try:
            return self._now()
        except Exception:
            return None

    def _record(self, name: str, measured) -> dict:
        st = _pdh.ticker_input(name, measured, paused=self._paused)
        self._states[name] = st
        if st.get("state") == _pdh.DISPUTED and name not in self._logged and self._log is not None:
            self._logged.add(name)
            try:
                self._log(_pdh.log_line(name, st))
            except Exception:
                pass
        return st

    def _read(self, names: list) -> None:
        """Read `names` (cleaned, not yet memoised) with ONE call, memoising each."""
        if not names:
            return
        if self._paused:
            for n in names:
                self._record(n, None)
            return
        at = self._measured_at()
        try:
            rows = self._crosscheck(list(names))
            measured = {"rows": rows if isinstance(rows, dict) else {}, "measured_at": at}
        except Exception:
            measured = None
        for n in names:
            self._record(n, measured)

    def prefetch(self, tickers) -> None:
        """ONE ``crosscheck(list)`` call for the not-yet-read names in `tickers`."""
        try:
            todo: list = []
            for t in (tickers if isinstance(tickers, (list, tuple, set, frozenset)) else []):
                n = _name(t)
                if n and n not in self._states and n not in todo:
                    todo.append(n)
            self._read(todo)
        except Exception:
            pass

    def state(self, ticker) -> dict:
        """The name's memoised `ticker_input` state; a name never read costs one per-name call."""
        n = _name(ticker)
        try:
            if n not in self._states:
                self._read([n] if n else [])
            st = self._states.get(n)
            return st if isinstance(st, dict) else _pdh.ticker_input(n, None, paused=True)
        except Exception:
            return _pdh.ticker_input(n, None, paused=True)

    def disputed(self) -> list:
        """The sorted tickers read as DISPUTED this run."""
        return sorted(n for n, st in self._states.items()
                      if isinstance(st, dict) and st.get("state") == _pdh.DISPUTED)


def make_reader(crosscheck, now, paused, log=None) -> PriceCheckReader:
    """A per-run reader over the injected `crosscheck` callable and `now` clock (an aware ET
    datetime, `market_time.now_et` in production). `paused` True = the validator is degraded:
    every name reads UNCHECKED with no call. `log` is called with one line per DISPUTED name."""
    return PriceCheckReader(crosscheck, now, paused, log)

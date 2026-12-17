"""PremarketBehindPrevCloseGuard C1: the data layer for Finnhub's raw /quote.

`FinnhubProvider.quote_or_none` returns the raw c / pc / t / h / l / o (the premarket
behind-close guard needs `t`, which `live_prices` drops), or None on every failure and for
an unconfigured key; `orchestrator.live_provider` is the small public lookup;
`data.fetch_finnhub_quote_or_none` / `data.finnhub_quote_ready` never raise.  The HTTP is
mocked everywhere: no test touches the network."""
import pytest
import requests

from stock_analyzer import api_health as ah
from stock_analyzer import data as dmod
from stock_analyzer.providers import finnhub_provider as fhp
from stock_analyzer.providers import orchestrator as orch

pytestmark = pytest.mark.fast

# conftest stubs `finnhub_quote_ready` to False for every other test; these tests need the real one
_REAL_READY = dmod.finnhub_quote_ready


@pytest.fixture(autouse=True)
def _fresh_health():
    ah.reset()
    yield
    ah.reset()


def _prov(key="FHKEY"):
    p = fhp.FinnhubProvider.__new__(fhp.FinnhubProvider)
    p._key = key
    return p


class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code


def _http_err(code, reason="x"):
    return requests.HTTPError(f"{code} Client Error: {reason}", response=_Resp(code))


_BODY = {"c": 231.75, "d": 2.1, "dp": 0.9, "h": 236.4, "l": 228.1, "o": 229.0, "pc": 229.65,
         "t": 1765832400}


# ── quote_or_none ────────────────────────────────────────────────────────────

def test_returns_the_raw_fields_including_the_timestamp(monkeypatch):
    calls = []

    def fake(url, params=None, **k):
        calls.append((url, dict(params)))
        return dict(_BODY)
    monkeypatch.setattr(fhp, "http_get_json", fake)
    q = _prov().quote_or_none("CRWD")
    assert q == {"c": 231.75, "pc": 229.65, "t": 1765832400, "h": 236.4, "l": 228.1, "o": 229.0}
    assert calls == [("https://finnhub.io/api/v1/quote", {"symbol": "CRWD", "token": "FHKEY"})]
    assert ah.get_health("finnhub")["level"] == "green"


def test_unconfigured_returns_none_and_makes_no_call(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no HTTP when unconfigured")
    monkeypatch.setattr(fhp, "http_get_json", boom)
    assert _prov(key=None).quote_or_none("CRWD") is None
    assert _prov(key="").quote_or_none("CRWD") is None


@pytest.mark.parametrize("c", [0, 0.0, None, -1.0, "0"])
def test_a_missing_or_non_positive_c_is_none(monkeypatch, c):
    monkeypatch.setattr(fhp, "http_get_json", lambda *a, **k: {**_BODY, "c": c})
    assert _prov().quote_or_none("ZZZ") is None


@pytest.mark.parametrize("body", [{}, [], None, "x"])
def test_an_empty_or_odd_body_is_none(monkeypatch, body):
    monkeypatch.setattr(fhp, "http_get_json", lambda *a, **k: body)
    assert _prov().quote_or_none("CRWD") is None


@pytest.mark.parametrize("exc", [
    _http_err(500), _http_err(429, "Too Many Requests"), requests.Timeout("slow"),
    requests.ConnectionError("down"), ValueError("HTTP 200 — empty response body")])
def test_any_failure_is_none_never_raises(monkeypatch, exc):
    def fake(*a, **k):
        raise exc
    monkeypatch.setattr(fhp, "http_get_json", fake)
    assert _prov().quote_or_none("CRWD") is None


def test_a_failure_is_recorded_in_api_health_like_live_prices(monkeypatch):
    def fake(*a, **k):
        raise _http_err(401, "Unauthorized")
    monkeypatch.setattr(fhp, "http_get_json", fake)
    assert _prov().quote_or_none("CRWD") is None
    h = ah.get_health("finnhub")
    assert h["auth_errors"] == 1 and h["level"] == "red"


def test_a_non_us_symbol_403_is_unsupported_not_an_auth_fault(monkeypatch):
    def fake(*a, **k):
        raise _http_err(403, "Forbidden")
    monkeypatch.setattr(fhp, "http_get_json", fake)
    assert _prov().quote_or_none("SHOP.TO") is None
    h = ah.get_health("finnhub")
    assert h["unsupported"] == 1 and h["auth_errors"] == 0


def test_live_prices_is_unchanged_and_still_drops_the_timestamp(monkeypatch):
    monkeypatch.setattr(fhp, "http_get_json", lambda *a, **k: dict(_BODY))
    out = _prov().live_prices(["CRWD"])
    assert set(out["CRWD"]) == {"price", "prev_close", "change_pct", "fetched_at", "source"}
    assert out["CRWD"]["price"] == 231.75 and out["CRWD"]["prev_close"] == 229.65


# ── orchestrator.live_provider ───────────────────────────────────────────────

class _P:
    def __init__(self, name):
        self.name = name


def test_live_provider_finds_a_named_provider_or_none(monkeypatch):
    fh, yf = _P("finnhub"), _P("yahoo_finance")
    monkeypatch.setattr(orch, "_live_price_providers", lambda: [fh, yf])
    assert orch.live_provider("finnhub") is fh
    assert orch.live_provider("yahoo_finance") is yf
    assert orch.live_provider("fmp") is None


def test_live_provider_with_no_configured_provider_is_none(monkeypatch):
    monkeypatch.setattr(orch, "_live_price_providers", lambda: [])
    assert orch.live_provider("finnhub") is None


def test_live_provider_never_raises(monkeypatch):
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(orch, "_live_price_providers", boom)
    assert orch.live_provider("finnhub") is None


# ── data wrappers ────────────────────────────────────────────────────────────

class _Prov:
    name = "finnhub"

    def __init__(self, ans=None, exc=None):
        self.ans, self.exc, self.seen = ans, exc, []

    def quote_or_none(self, t):
        self.seen.append(t)
        if self.exc:
            raise self.exc
        return self.ans


def test_fetch_finnhub_quote_returns_the_providers_answer(monkeypatch):
    p = _Prov(ans={"c": 1.0, "t": 5})
    monkeypatch.setattr(dmod._orch, "live_provider", lambda name: p if name == "finnhub" else None)
    assert dmod.fetch_finnhub_quote_or_none("CRWD") == {"c": 1.0, "t": 5}
    assert p.seen == ["CRWD"]


def test_fetch_finnhub_quote_without_a_provider_is_none(monkeypatch):
    monkeypatch.setattr(dmod._orch, "live_provider", lambda name: None)
    assert dmod.fetch_finnhub_quote_or_none("CRWD") is None


def test_fetch_finnhub_quote_never_raises(monkeypatch):
    monkeypatch.setattr(dmod._orch, "live_provider", lambda name: _Prov(exc=RuntimeError("x")))
    assert dmod.fetch_finnhub_quote_or_none("CRWD") is None

    def boom(name):
        raise RuntimeError("y")
    monkeypatch.setattr(dmod._orch, "live_provider", boom)
    assert dmod.fetch_finnhub_quote_or_none("CRWD") is None


def test_finnhub_quote_ready_follows_the_provider_lookup(monkeypatch):
    monkeypatch.setattr(dmod._orch, "live_provider", lambda name: _Prov())
    assert _REAL_READY() is True
    monkeypatch.setattr(dmod._orch, "live_provider", lambda name: None)
    assert _REAL_READY() is False

    def boom(name):
        raise RuntimeError("z")
    monkeypatch.setattr(dmod._orch, "live_provider", boom)
    assert _REAL_READY() is False

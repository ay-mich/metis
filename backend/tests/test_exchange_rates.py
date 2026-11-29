from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest

import metis.analytics.exchange_rates as fx
from metis.analytics.exchange_rates import (
    _is_recent,
    _parse_ecb_rate,
    get_aud_exchange_rate,
)

FEED = b"""<Envelope xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube><Cube time="2026-11-27">
    <Cube currency="USD" rate="1.25"/><Cube currency="AUD" rate="1.875"/>
  </Cube></Cube>
</Envelope>"""


def test_ecb_cross_rate_uses_the_same_observation_date():
    assert _parse_ecb_rate(FEED) == {"aud_per_usd": 1.5, "as_of": "2026-11-27"}


@pytest.mark.parametrize("rate", [b"0", b"NaN", b"Infinity", b"-1"])
def test_invalid_reference_rates_are_rejected(rate):
    with pytest.raises(ValueError, match="Invalid ECB rates"):
        _parse_ecb_rate(FEED.replace(b"1.25", rate))


def test_parse_ecb_rate_guards_size_xxe_structure_and_ratio():
    with pytest.raises(ValueError, match="Unexpected ECB XML size"):
        _parse_ecb_rate(b"x" * 32_769)

    with pytest.raises(ValueError, match="Unexpected ECB XML"):
        _parse_ecb_rate(b"<!DOCTYPE foo>" + FEED)

    with pytest.raises(ValueError, match="Missing ECB rate date"):
        _parse_ecb_rate(b'<Envelope xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"/>')

    missing_aud = b"""<Envelope xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
      <Cube><Cube time="2026-11-27"><Cube currency="USD" rate="1.25"/></Cube></Cube>
    </Envelope>"""
    with pytest.raises(KeyError):
        _parse_ecb_rate(missing_aud)

    extreme_ratio = b"""<Envelope xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
      <Cube><Cube time="2026-11-27">
        <Cube currency="USD" rate="0.01"/><Cube currency="AUD" rate="5.0"/>
      </Cube></Cube>
    </Envelope>"""
    with pytest.raises(ValueError, match="Invalid USD to AUD rate"):
        _parse_ecb_rate(extreme_ratio)


def test_is_recent_enforces_seven_day_window(monkeypatch):
    class _FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 28, 12, 0, tzinfo=tz or UTC)

    monkeypatch.setattr(fx, "datetime", _FixedDateTime)
    assert _is_recent({"aud_per_usd": 1.5, "as_of": "2026-11-28"}) is True
    assert _is_recent({"aud_per_usd": 1.5, "as_of": "2026-11-21"}) is True
    assert _is_recent({"aud_per_usd": 1.5, "as_of": "2026-11-20"}) is False
    # Allow 1-day-ahead CET/UTC midnight tolerance, reject 2+ days ahead
    assert _is_recent({"aud_per_usd": 1.5, "as_of": "2026-11-29"}) is True
    assert _is_recent({"aud_per_usd": 1.5, "as_of": "2026-11-30"}) is False


@pytest.mark.asyncio
async def test_get_aud_exchange_rate_caches_and_backs_off_on_error(monkeypatch):
    today = datetime.now(UTC).date()
    fresh_feed = FEED.replace(b"2026-11-27", today.isoformat().encode("ascii"))
    stale_feed = FEED.replace(b"2026-11-27", (today - timedelta(days=10)).isoformat().encode("ascii"))

    clock = {"now": 1000.0}
    monkeypatch.setattr(fx, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(fx, "_cached_rate", None)
    monkeypatch.setattr(fx, "_retry_at", 0.0)

    calls = 0
    mode = {"behavior": "ok"}

    class _FakeResponse:
        def __init__(self, content: bytes) -> None:
            self.content = content
            self.headers = {}

        def raise_for_status(self) -> None:
            return None

        async def aiter_raw(self):
            yield self.content

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        @asynccontextmanager
        async def stream(self, method: str, url: str, headers: dict):
            nonlocal calls
            assert (method, url, headers) == ("GET", fx._ECB_URL, {"Accept-Encoding": "identity"})
            calls += 1
            if mode["behavior"] == "error":
                raise httpx.ConnectError("network down")
            if mode["behavior"] == "oversized":
                yield _FakeResponse(b" " * 32_769)
            else:
                yield _FakeResponse(stale_feed if mode["behavior"] == "stale" else fresh_feed)

    monkeypatch.setattr(fx.httpx, "AsyncClient", _FakeClient)

    # 1. First call fetches and caches
    rate1 = await get_aud_exchange_rate()
    assert rate1 == {"aud_per_usd": 1.5, "as_of": today.isoformat()}
    assert calls == 1

    # 2. Second call within 6h uses cache without HTTP fetch
    clock["now"] += 60.0
    rate2 = await get_aud_exchange_rate()
    assert rate2 == rate1
    assert calls == 1

    # 3. After expiry, network error triggers 300s backoff and still serves recent cached value
    clock["now"] += 6 * 3600
    mode["behavior"] = "error"
    rate3 = await get_aud_exchange_rate()
    assert rate3 == rate1
    assert calls == 2

    # 4. During backoff window, no HTTP request is made
    clock["now"] += 100.0
    assert await get_aud_exchange_rate() == rate1
    assert calls == 2

    # 5. Cold cache + stale feed triggers backoff and returns None
    monkeypatch.setattr(fx, "_cached_rate", None)
    clock["now"] += 300.0
    mode["behavior"] = "stale"
    assert await get_aud_exchange_rate() is None
    assert calls == 3

    clock["now"] += 300.0
    mode["behavior"] = "oversized"
    assert await get_aud_exchange_rate() is None
    assert calls == 4

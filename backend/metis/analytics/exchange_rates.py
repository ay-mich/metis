"""Indicative USD-to-AUD conversion used only for dashboard display."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import TypedDict
from xml.etree import ElementTree

import httpx

_ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
_FEED_NAMESPACE = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"
_MAX_RATE_AGE = timedelta(days=7)
_MAX_FEED_BYTES = 32_768


class DisplayExchangeRate(TypedDict):
    aud_per_usd: float
    as_of: str


def _parse_ecb_rate(payload: bytes) -> DisplayExchangeRate:
    if len(payload) > _MAX_FEED_BYTES:
        raise ValueError("Unexpected ECB XML size")
    xml = payload.decode("utf-8")
    if "<!" in xml:
        raise ValueError("Unexpected ECB XML")
    # Accept only bounded UTF-8 and reject all declaration syntax, including DTDs and entities.
    root = ElementTree.fromstring(xml)  # nosec B314
    day = root.find(f"./{_FEED_NAMESPACE}Cube/{_FEED_NAMESPACE}Cube")
    if day is None:
        raise ValueError("Missing ECB rate date")
    as_of = date.fromisoformat(day.attrib["time"])
    rates = {item.attrib.get("currency"): item.attrib.get("rate", "0") for item in day}
    usd, aud = Decimal(rates["USD"]), Decimal(rates["AUD"])
    if not all(rate.is_finite() and 0 < rate < 1000 for rate in (usd, aud)):
        raise ValueError("Invalid ECB rates")
    ratio = round(float(aud / usd), 8)
    if not 0 < ratio < 100:
        raise ValueError("Invalid USD to AUD rate")
    return {"aud_per_usd": ratio, "as_of": as_of.isoformat()}


_cached_rate: DisplayExchangeRate | None = None
_retry_at = 0.0
_refresh_lock_state: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None


def _get_refresh_lock() -> asyncio.Lock:
    global _refresh_lock_state
    loop = asyncio.get_running_loop()
    if _refresh_lock_state is None or _refresh_lock_state[0] is not loop:
        _refresh_lock_state = (loop, asyncio.Lock())
    return _refresh_lock_state[1]


def _is_recent(rate: DisplayExchangeRate) -> bool:
    age = datetime.now(UTC).date() - date.fromisoformat(rate["as_of"])
    return timedelta(days=-1) <= age <= _MAX_RATE_AGE


async def get_aud_exchange_rate() -> DisplayExchangeRate | None:
    global _cached_rate, _retry_at
    async with _get_refresh_lock():
        if monotonic() >= _retry_at:
            try:
                feed = bytearray()
                async with (
                    asyncio.timeout(3),
                    httpx.AsyncClient(timeout=1.5, trust_env=False, follow_redirects=False) as client,
                    client.stream("GET", _ECB_URL, headers={"Accept-Encoding": "identity"}) as response,
                ):
                    response.raise_for_status()
                    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                        raise ValueError("Unexpected ECB content encoding")
                    async for chunk in response.aiter_raw():
                        if len(chunk) > _MAX_FEED_BYTES - len(feed):
                            raise ValueError("Unexpected ECB XML size")
                        feed.extend(chunk)
                rate = _parse_ecb_rate(bytes(feed))
                if not _is_recent(rate):
                    raise ValueError("Out-of-date ECB rate")
            except (httpx.HTTPError, TimeoutError, ValueError, InvalidOperation, ElementTree.ParseError, KeyError):
                _retry_at = monotonic() + 300
            else:
                _cached_rate = rate
                _retry_at = monotonic() + 6 * 3600
        return _cached_rate if _cached_rate and _is_recent(_cached_rate) else None

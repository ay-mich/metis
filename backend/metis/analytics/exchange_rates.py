"""Indicative USD-to-display-currency conversion used only for dashboard display."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Literal, TypedDict
from xml.etree import ElementTree

import httpx

_ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
_FEED_NAMESPACE = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"
_MAX_RATE_AGE = timedelta(days=7)
_MAX_FEED_BYTES = 32_768

SupportedCurrency = Literal["USD", "AUD", "EUR", "GBP", "CAD", "NZD", "SGD", "JPY"]

SUPPORTED_DISPLAY_CURRENCIES: tuple[SupportedCurrency, ...] = (
    "USD",
    "AUD",
    "EUR",
    "GBP",
    "CAD",
    "NZD",
    "SGD",
    "JPY",
)

_MAX_USD_RATIO: dict[str, float] = {
    "JPY": 1000.0,
}
_DEFAULT_MAX_USD_RATIO = 100.0


class EcbExchangeRates(TypedDict):
    rates_per_usd: dict[str, float]
    as_of: str


class DisplayExchangeRate(TypedDict):
    currency: str
    rate_per_usd: float
    as_of: str


def _parse_ecb_rates(payload: bytes) -> EcbExchangeRates:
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
    raw_rates = {item.attrib.get("currency"): item.attrib.get("rate", "0") for item in day}
    usd = Decimal(raw_rates["USD"])
    if not (usd.is_finite() and 0 < usd < 1000):
        raise ValueError("Invalid ECB rates")

    rates_per_usd: dict[str, float] = {"USD": 1.0}
    eur_ratio = round(float(Decimal(1) / usd), 8)
    if not 0 < eur_ratio < _DEFAULT_MAX_USD_RATIO:
        raise ValueError("Invalid USD to EUR rate")
    rates_per_usd["EUR"] = eur_ratio

    for currency in SUPPORTED_DISPLAY_CURRENCIES:
        if currency in ("USD", "EUR"):
            continue
        raw_val = raw_rates.get(currency)
        if raw_val is None:
            continue
        parsed = Decimal(raw_val)
        if not (parsed.is_finite() and 0 < parsed < 1000):
            raise ValueError("Invalid ECB rates")
        ratio = round(float(parsed / usd), 8)
        max_ratio = _MAX_USD_RATIO.get(currency, _DEFAULT_MAX_USD_RATIO)
        if not 0 < ratio < max_ratio:
            raise ValueError(f"Invalid USD to {currency} rate")
        rates_per_usd[currency] = ratio

    return {"rates_per_usd": rates_per_usd, "as_of": as_of.isoformat()}


_cached_rates: EcbExchangeRates | None = None
_retry_at = 0.0
_refresh_lock_state: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None


def _get_refresh_lock() -> asyncio.Lock:
    global _refresh_lock_state
    loop = asyncio.get_running_loop()
    if _refresh_lock_state is None or _refresh_lock_state[0] is not loop:
        _refresh_lock_state = (loop, asyncio.Lock())
    return _refresh_lock_state[1]


def _is_recent(rates: EcbExchangeRates | DisplayExchangeRate) -> bool:
    age = datetime.now(UTC).date() - date.fromisoformat(rates["as_of"])
    return timedelta(days=-1) <= age <= _MAX_RATE_AGE


async def get_display_exchange_rate(currency: str) -> DisplayExchangeRate | None:
    """Return the cached indicative USD-to-currency rate from the daily ECB feed."""
    global _cached_rates, _retry_at
    code = currency.strip().upper()
    if code == "USD" or code not in SUPPORTED_DISPLAY_CURRENCIES:
        return None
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
                rates = _parse_ecb_rates(bytes(feed))
                if not _is_recent(rates):
                    raise ValueError("Out-of-date ECB rate")
            except (httpx.HTTPError, TimeoutError, ValueError, InvalidOperation, ElementTree.ParseError, KeyError):
                _retry_at = monotonic() + 300
            else:
                _cached_rates = rates
                _retry_at = monotonic() + 6 * 3600
        if not (_cached_rates and _is_recent(_cached_rates)):
            return None
        ratio = _cached_rates["rates_per_usd"].get(code)
        if ratio is None:
            return None
        return {
            "currency": code,
            "rate_per_usd": ratio,
            "as_of": _cached_rates["as_of"],
        }

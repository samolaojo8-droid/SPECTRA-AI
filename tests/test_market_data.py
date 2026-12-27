import asyncio

import pytest

from data.market_data import (
    MarketDataClient,
    MarketDataError,
)


# ============================================================
# MOCK MARKET DATA CLIENT
# ============================================================

class MockMarketDataClient(MarketDataClient):

    def __init__(self, response=None):

        super().__init__(
            api_key="test-api-key",
        )

        self.response = response or {}

        self.requests = []

    async def _get(
        self,
        endpoint,
        params=None,
    ):

        self.requests.append({
            "endpoint": endpoint,
            "params": params,
        })

        return self.response


# ============================================================
# TEST DATA
# ============================================================

def make_candles(
    count=100,
    start=1700000000,
    interval=60,
):

    candles = []

    price = 1.1000

    for index in range(count):

        open_price = price

        close_price = price + 0.0002

        high_price = close_price + 0.0001

        low_price = open_price - 0.0001

        candles.append({
            "time": start + (index * interval),
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
        })

        price = close_price

    return candles


def make_client(candles=None):

    response = {
        "candles": (
            candles
            if candles is not None
            else make_candles()
        )
    }

    return MockMarketDataClient(
        response=response
    )


# ============================================================
# INITIALIZATION TESTS
# ============================================================

def test_client_initialization():

    client = MarketDataClient(
        api_key="test-key",
    )

    assert client.api_key == "test-key"

    assert client.timeout == 15.0


def test_custom_timeout():

    client = MarketDataClient(
        timeout=30,
    )

    assert client.timeout == 30


@pytest.mark.parametrize(
    "timeout",
    [
        0,
        -1,
        float("inf"),
        float("nan"),
        True,
        "15",
        None,
    ],
)
def test_invalid_timeout_rejected(timeout):

    if timeout is None:
        return

    with pytest.raises(ValueError):

        MarketDataClient(
            timeout=timeout
        )


# ============================================================
# HEADER TESTS
# ============================================================

def test_headers_include_authorization():

    client = MarketDataClient(
        api_key="test-key",
    )

    headers = client._headers()

    assert headers["Authorization"] == (
        "Bearer test-key"
    )

    assert headers["Accept"] == "application/json"


def test_headers_without_api_key():

    client = MarketDataClient(
        api_key="",
    )

    headers = client._headers()

    assert "Authorization" not in headers


# ============================================================
# MARKET VALIDATION
# ============================================================

@pytest.mark.parametrize(
    "market, expected",
    [
        ("OTC", "OTC"),
        ("NORMAL", "NORMAL"),
        ("otc", "OTC"),
        (" normal ", "NORMAL"),
    ],
)
def test_market_normalization(market, expected):

    assert MarketDataClient.normalize_market(
        market
    ) == expected


@pytest.mark.parametrize(
    "market",
    [
        "INVALID",
        "",
        None,
        123,
        [],
    ],
)
def test_invalid_market_rejected(market):

    with pytest.raises(MarketDataError):

        MarketDataClient.normalize_market(
            market
        )


# ============================================================
# TIMEFRAME VALIDATION
# ============================================================

@pytest.mark.parametrize(
    "timeframe, expected",
    [
        ("5s", "5s"),
        ("15s", "15s"),
        ("30s", "30s"),
        ("1m", "1m"),
        ("2m", "2m"),
        ("3m", "3m"),
        ("5m", "5m"),
        ("1M", "1m"),
    ],
)
def test_timeframe_normalization(
    timeframe,
    expected,
):

    assert MarketDataClient.normalize_timeframe(
        timeframe
    ) == expected


@pytest.mark.parametrize(
    "timeframe",
    [
        "10s",
        "10m",
        "1
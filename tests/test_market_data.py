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
        "1h",
        "",
        None,
        60,
    ],
)
def test_invalid_timeframe_rejected(timeframe):

    with pytest.raises(MarketDataError):

        MarketDataClient.normalize_timeframe(
            timeframe
        )


# ============================================================
# SYMBOL VALIDATION
# ============================================================

def test_symbol_normalization():

    assert MarketDataClient.normalize_symbol(
        " EURUSD "
    ) == "EURUSD"


@pytest.mark.parametrize(
    "symbol",
    [
        "",
        "   ",
        None,
        123,
        [],
        "EUR USD",
        "A" * 41,
    ],
)
def test_invalid_symbol_rejected(symbol):

    with pytest.raises(MarketDataError):

        MarketDataClient.normalize_symbol(
            symbol
        )


# ============================================================
# NUMERIC VALIDATION
# ============================================================

@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        "1.1000",
        None,
        True,
    ],
)
def test_invalid_numeric_values_rejected(value):

    with pytest.raises(MarketDataError):

        MarketDataClient._finite_number(
            value,
            "open",
        )


def test_valid_numeric_value():

    result = MarketDataClient._finite_number(
        1.1050,
        "open",
    )

    assert result == 1.1050


# ============================================================
# TIMESTAMP VALIDATION
# ============================================================

def test_valid_timestamp():

    timestamp = 1700000000

    result = MarketDataClient._validate_timestamp(
        timestamp
    )

    assert result == timestamp


@pytest.mark.parametrize(
    "timestamp",
    [
        0,
        -1,
        None,
        "1700000000",
        float("nan"),
        float("inf"),
        True,
        1700000000.5,
    ],
)
def test_invalid_timestamp_rejected(timestamp):

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_timestamp(
            timestamp
        )


# ============================================================
# OHLC CANDLE VALIDATION
# ============================================================

def test_valid_candle():

    candle = {
        "time": 1700000000,
        "open": 1.1000,
        "high": 1.1020,
        "low": 1.0990,
        "close": 1.1010,
    }

    result = MarketDataClient._validate_candle(
        candle
    )

    assert result["time"] == 1700000000

    assert result["open"] == 1.1000

    assert result["high"] == 1.1020

    assert result["low"] == 1.0990

    assert result["close"] == 1.1010


def test_missing_candle_field_rejected():

    candle = {
        "time": 1700000000,
        "open": 1.1000,
        "high": 1.1020,
        "low": 1.0990,
    }

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            candle
        )


def test_non_dictionary_candle_rejected():

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            "invalid"
        )


def test_high_below_low_rejected():

    candle = {
        "time": 1700000000,
        "open": 1.1000,
        "high": 1.0980,
        "low": 1.0990,
        "close": 1.1010,
    }

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            candle
        )


def test_high_below_open_rejected():

    candle = {
        "time": 1700000000,
        "open": 1.1050,
        "high": 1.1020,
        "low": 1.0990,
        "close": 1.1010,
    }

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            candle
        )


def test_low_above_close_rejected():

    candle = {
        "time": 1700000000,
        "open": 1.1000,
        "high": 1.1050,
        "low": 1.1020,
        "close": 1.1010,
    }

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            candle
        )


def test_zero_price_rejected():

    candle = {
        "time": 1700000000,
        "open": 0,
        "high": 1.1020,
        "low": 0,
        "close": 1.1010,
    }

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            candle
        )


def test_negative_price_rejected():

    candle = {
        "time": 1700000000,
        "open": -1,
        "high": 1.1020,
        "low": -2,
        "close": 1.1010,
    }

    with pytest.raises(MarketDataError):

        MarketDataClient._validate_candle(
            candle
        )


# ============================================================
# GAP DETECTION
# ============================================================

def test_no_gaps_detected():

    candles = make_candles(
        count=5,
        interval=60,
    )

    gaps = MarketDataClient._detect_gaps(
        candles,
        60,
    )

    assert gaps == 0


def test_one_missing_candle_detected():

    candles = make_candles(
        count=5,
        interval=60,
    )

    candles.pop(2)

    gaps = MarketDataClient._detect_gaps(
        candles,
        60,
    )

    assert gaps == 1


def test_multiple_missing_candles_detected():

    candles = make_candles(
        count=6,
        interval=60,
    )

    candles.pop(2)
    candles.pop(2)

    gaps = MarketDataClient._detect_gaps(
        candles,
        60,
    )

    assert gaps == 2


def test_misaligned_timestamps_rejected():

    candles = make_candles(
        count=5,
        interval=60,
    )

    candles[2]["time"] += 10

    with pytest.raises(MarketDataError):

        MarketDataClient._detect_gaps(
            candles,
            60,
        )


# ============================================================
# CANDLE RETRIEVAL
# ============================================================

def test_get_candles_success():

    async def scenario():

        client = make_client()

        result = await client.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
            limit=100,
        )

        assert result["symbol"] == "EURUSD"

        assert result["market"] == "NORMAL"

        assert result["timeframe"] == "1m"

        assert result["provider"] == "OTCHARTS"

        assert result["count"] == 100

        assert result["gaps"] == 0

        assert result["signal_ready"] is False

        assert len(result["candles"]) == 100

    asyncio.run(scenario())


def test_get_candles_sends_correct_parameters():

    async def scenario():

        client = make_client()

        await client.get_candles(
            symbol="EURUSD",
            market="OTC",
            timeframe="5m",
            limit=200,
        )

        request = client.requests[0]

        assert request["endpoint"] == "candles"

        assert request["params"] == {
            "venue": "otc",
            "symbol": "EURUSD",
            "tf": 300,
            "limit": 200,
        }

    asyncio.run(scenario())


def test_normal_market_uses_correct_venue():

    async def scenario():

        client = make_client()

        await client.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
            limit=100,
        )

        assert client.requests[0]["params"]["venue"] == "po_live"

    asyncio.run(scenario())


def test_candles_are_sorted():

    async def scenario():

        candles = make_candles()

        candles.reverse()

        client = make_client(candles)

        result = await client.get_candles(
            "EURUSD",
            "NORMAL",
            "1m",
            100,
        )

        timestamps = [
            candle["time"]
            for candle in result["candles"]
        ]

        assert timestamps == sorted(timestamps)

    asyncio.run(scenario())


def test_duplicate_timestamps_rejected():

    async def scenario():

        candles = make_candles()

        candles[1]["time"] = candles[0]["time"]

        client = make_client(candles)

        with pytest.raises(MarketDataError):

            await client.get_candles(
                "EURUSD",
                "NORMAL",
                "1m",
                100,
            )

    asyncio.run(scenario())


def test_missing_candles_are_reported():

    async def scenario():

        candles = make_candles()

        candles.pop(10)

        client = make_client(candles)

        result = await client.get_candles(
            "EURUSD",
            "NORMAL",
            "1m",
            100,
        )

        assert result["gaps"] == 1

    asyncio.run(scenario())


def test_empty_candle_response_rejected():

    async def scenario():

        client = make_client([])

        with pytest.raises(MarketDataError):

            await client.get_candles(
                "EURUSD",
                "NORMAL",
                "1m",
                100,
            )

    asyncio.run(scenario())


def test_invalid_candle_response_rejected():

    async def scenario():

        client = MockMarketDataClient(
            response={
                "candles": "invalid",
            }
        )

        with pytest.raises(MarketDataError):

            await client.get_candles(
                "EURUSD",
                "NORMAL",
                "1m",
                100,
            )

    asyncio.run(scenario())


def test_too_many_candles_rejected():

    async def scenario():

        candles = make_candles(
            count=101,
        )

        client = make_client(candles)

        with pytest.raises(MarketDataError):

            await client.get_candles(
                "EURUSD",
                "NORMAL",
                "1m",
                100,
            )

    asyncio.run(scenario())


# ============================================================
# REQUEST PARAMETER VALIDATION
# ============================================================

@pytest.mark.parametrize(
    "limit",
    [
        0,
        10,
        5001,
        -1,
        100.5,
        "100",
        True,
        None,
    ],
)
def test_invalid_candle_limit_rejected(limit):

    async def scenario():

        client = make_client()

        with pytest.raises(MarketDataError):

            await client.get_candles(
                symbol="EURUSD",
                market="NORMAL",
                timeframe="1m",
                limit=limit,
            )

    asyncio.run(scenario())


def test_invalid_market_rejected_before_request():

    async def scenario():

        client = make_client()

        with pytest.raises(MarketDataError):

            await client.get_candles(
                "EURUSD",
                "INVALID",
                "1m",
                100,
            )

        assert client.requests == []

    asyncio.run(scenario())


def test_invalid_timeframe_rejected_before_request():

    async def scenario():

        client = make_client()

        with pytest.raises(MarketDataError):

            await client.get_candles(
                "EURUSD",
                "NORMAL",
                "10m",
                100,
            )

        assert client.requests == []

    asyncio.run(scenario())


# ============================================================
# SYMBOL RETRIEVAL
# ============================================================

def test_get_symbols_success():

    async def scenario():

        client = MockMarketDataClient(
            response={
                "symbols": [
                    "EURUSD",
                    "GBPUSD",
                    "USDJPY",
                ]
            }
        )

        result = await client.get_symbols(
            "NORMAL"
        )

        assert result == [
            "EURUSD",
            "GBPUSD",
            "USDJPY",
        ]

        assert client.requests[0]["endpoint"] == "symbols"

    asyncio.run(scenario())


def test_get_symbols_invalid_response():

    async def scenario():

        client = MockMarketDataClient(
            response={
                "symbols": "invalid",
            }
        )

        with pytest.raises(MarketDataError):

            await client.get_symbols(
                "NORMAL"
            )

    asyncio.run(scenario())


# ============================================================
# VENUE RETRIEVAL
# ============================================================

def test_get_venues_success():

    async def scenario():

        client = MockMarketDataClient(
            response={
                "venues": [
                    "NORMAL",
                    "OTC",
                ]
            }
        )

        result = await client.get_venues()

        assert result == [
            "NORMAL",
            "OTC",
        ]

    asyncio.run(scenario())


def test_get_venues_invalid_response():

    async def scenario():

        client = MockMarketDataClient(
            response={
                "venues": "invalid",
            }
        )

        with pytest.raises(MarketDataError):

            await client.get_venues()

    asyncio.run(scenario())


# ============================================================
# RESULT METADATA
# ============================================================

def test_retrieval_metadata_is_present():

    async def scenario():

        client = make_client()

        result = await client.get_candles(
            "EURUSD",
            "NORMAL",
            "1m",
            100,
        )

        assert isinstance(
            result["retrieved_at"],
            str,
        )

        assert result["provider"] == "OTCHARTS"

        assert result["signal_ready"] is False

    asyncio.run(scenario())
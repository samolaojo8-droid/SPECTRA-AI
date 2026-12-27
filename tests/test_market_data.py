import asyncio
from unittest.mock import AsyncMock

import pytest

from data.market_data import (
    MarketDataClient,
    MarketDataError,
)


def run_async(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture
def client():
    return MarketDataClient()


def valid_candles(count=60):
    candles = []

    for i in range(count):
        price = 1.1000 + (i * 0.0001)

        candles.append({
            "time": 1700000000 + (i * 60),
            "open": price,
            "high": price + 0.0005,
            "low": price - 0.0005,
            "close": price + 0.0002,
        })

    return candles


def test_supported_venues(client):
    assert client.VENUES["OTC"] == "otc"
    assert client.VENUES["NORMAL"] == "po_live"


def test_supported_timeframes(client):
    assert client.TIMEFRAMES["1m"] == 60
    assert client.TIMEFRAMES["5m"] == 300
    assert client.TIMEFRAMES["30s"] == 30


def test_unsupported_market_raises_error(client):
    with pytest.raises(MarketDataError):
        run_async(client.get_symbols("INVALID"))


def test_unsupported_candle_market_raises_error(client):
    with pytest.raises(MarketDataError):
        run_async(
            client.get_candles(
                "EURUSD",
                market="INVALID",
            )
        )


def test_unsupported_timeframe_raises_error(client):
    with pytest.raises(MarketDataError):
        run_async(
            client.get_candles(
                "EURUSD",
                timeframe="10m",
            )
        )


@pytest.mark.parametrize("limit", [59, 5001, 0, -1])
def test_invalid_candle_limit_raises_error(client, limit):
    with pytest.raises(MarketDataError):
        run_async(
            client.get_candles(
                "EURUSD",
                limit=limit,
            )
        )


@pytest.mark.parametrize("symbol", ["", None, 123])
def test_invalid_symbol_raises_error(client, symbol):
    with pytest.raises(MarketDataError):
        run_async(
            client.get_candles(
                symbol=symbol,
            )
        )


def test_empty_provider_response_raises_error(client):
    client._get = AsyncMock(
        return_value={"candles": []}
    )

    with pytest.raises(MarketDataError):
        run_async(
            client.get_candles("EURUSD")
        )


def test_valid_candles_are_normalized(client):
    candles = valid_candles()

    client._get = AsyncMock(
        return_value={"candles": candles}
    )

    result = run_async(
        client.get_candles(
            "EURUSD",
            market="NORMAL",
            timeframe="1m",
            limit=100,
        )
    )

    assert result["symbol"] == "EURUSD"
    assert result["market"] == "NORMAL"
    assert result["timeframe"] == "1m"
    assert result["count"] == 60
    assert result["provider"] == "OTCHARTS"
    assert result["signal_ready"] is False

    assert len(result["candles"]) == 60


def test_candles_are_sorted_by_timestamp(client):
    candles = valid_candles()

    candles.reverse()

    client._get = AsyncMock(
        return_value={"candles": candles}
    )

    result = run_async(
        client.get_candles("EURUSD")
    )

    timestamps = [
        candle["time"]
        for candle in result["candles"]
    ]

    assert timestamps == sorted(timestamps)


def test_duplicate_timestamps_are_rejected(client):
    candles = valid_candles()

    candles.append(candles[0].copy())

    client._get = AsyncMock(
        return_value={"candles": candles}
    )

    with pytest.raises(
        MarketDataError,
        match="Duplicate",
    ):
        run_async(
            client.get_candles("EURUSD")
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("high", 0.5),
        ("low", 2.0),
        ("open", 5.0),
        ("close", 5.0),
    ],
)
def test_invalid_ohlc_relationship_is_rejected(
    client,
    field,
    value,
):
    candles = valid_candles()
    candles[0][field] = value

    client._get = AsyncMock(
        return_value={"candles": candles}
    )

    with pytest.raises(MarketDataError):
        run_async(
            client.get_candles("EURUSD")
        )


def test_provider_parameters_are_correct(client):
    client._get = AsyncMock(
        return_value={
            "candles": valid_candles()
        }
    )

    run_async(
        client.get_candles(
            "EURUSD",
            market="OTC",
            timeframe="5m",
            limit=200,
        )
    )

    client._get.assert_awaited_once_with(
        "candles",
        {
            "venue": "otc",
            "symbol": "EURUSD",
            "tf": 300,
            "limit": 200,
        },
    )


def test_market_data_includes_retrieval_timestamp(client):
    client._get = AsyncMock(
        return_value={
            "candles": valid_candles()
        }
    )

    result = run_async(
        client.get_candles("EURUSD")
    )

    assert result["retrieved_at"]
    assert result["gaps"] is None
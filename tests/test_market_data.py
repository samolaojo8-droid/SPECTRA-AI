import asyncio

import httpx
import pytest

from data.market_data import MarketDataClient, MarketDataError


API_KEY = "test_otcharts_key"


def make_client(handler):
    transport = httpx.MockTransport(handler)

    http_client = httpx.AsyncClient(
        transport=transport,
        base_url="https://otcharts.com",
    )

    return MarketDataClient(
        api_key=API_KEY,
        http_client=http_client,
    ), http_client


def valid_candle(timestamp):
    return {
        "time": timestamp,
        "open": 1.1000,
        "high": 1.1020,
        "low": 1.0990,
        "close": 1.1010,
        "volume": 100,
    }


def test_market_venue_mapping():
    assert MarketDataClient.VENUES["OTC"] == "otc"
    assert MarketDataClient.VENUES["NORMAL"] == "po_live"


def test_timeframe_mapping():
    assert MarketDataClient.TIMEFRAMES["1m"] == 60
    assert MarketDataClient.TIMEFRAMES["5m"] == 300
    assert MarketDataClient.TIMEFRAMES["1h"] == 3600


def test_validate_market():
    assert MarketDataClient._validate_market("otc") == "OTC"
    assert MarketDataClient._validate_market(" normal ") == "NORMAL"

    with pytest.raises(MarketDataError):
        MarketDataClient._validate_market("INVALID")


def test_validate_symbol():
    assert MarketDataClient._validate_symbol("EURUSD_otc") == "EURUSD_otc"

    with pytest.raises(MarketDataError):
        MarketDataClient._validate_symbol("")

    with pytest.raises(MarketDataError):
        MarketDataClient._validate_symbol("x" * 41)


def test_validate_timeframe():
    assert MarketDataClient._validate_timeframe("1m") == 60

    with pytest.raises(MarketDataError):
        MarketDataClient._validate_timeframe("7m")


def test_validate_limit():
    assert MarketDataClient._validate_limit(300) == 300
    assert MarketDataClient._validate_limit(5000) == 5000

    for invalid in (0, 5001, -1, True, 1.5, "300"):
        with pytest.raises(MarketDataError):
            MarketDataClient._validate_limit(invalid)


def test_missing_api_key():
    client = MarketDataClient(api_key="")

    with pytest.raises(MarketDataError, match="not configured"):
        asyncio.run(client.get_usage())


def test_validate_candle():
    candle = MarketDataClient._validate_candle(
        valid_candle(1700000000)
    )

    assert candle["time"] == 1700000000
    assert candle["close"] == 1.1010
    assert candle["volume"] == 100.0


@pytest.mark.parametrize(
    "changes",
    [
        {"time": 0},
        {"open": -1},
        {"high": 1.0},
        {"low": 1.2},
        {"volume": -1},
        {"close": float("nan")},
        {"volume": float("inf")},
        {"time": "invalid"},
    ],
)
def test_invalid_candles(changes):
    candle = valid_candle(1700000000)
    candle.update(changes)

    with pytest.raises(MarketDataError):
        MarketDataClient._validate_candle(candle)


def test_candle_missing_required_field():
    candle = valid_candle(1700000000)
    del candle["volume"]

    with pytest.raises(MarketDataError):
        MarketDataClient._validate_candle(candle)


def test_detect_gaps_without_missing_bars():
    candles = [
        {"time": 1700000000},
        {"time": 1700000060},
        {"time": 1700000120},
    ]

    result = MarketDataClient._detect_gaps(candles, 60)

    assert result == {
        "runs": 0,
        "missingBars": 0,
    }


def test_detect_gaps_with_missing_bars():
    candles = [
        {"time": 1700000000},
        {"time": 1700000120},
        {"time": 1700000180},
        {"time": 1700000300},
    ]

    result = MarketDataClient._detect_gaps(candles, 60)

    assert result == {
        "runs": 2,
        "missingBars": 2,
    }


def test_detect_gaps_rejects_duplicate_or_reversed_timestamps():
    candles = [
        {"time": 1700000060},
        {"time": 1700000000},
    ]

    with pytest.raises(MarketDataError):
        MarketDataClient._detect_gaps(candles, 60)


def test_detect_gaps_rejects_unaligned_timestamps():
    candles = [
        {"time": 1700000000},
        {"time": 1700000061},
    ]

    with pytest.raises(MarketDataError):
        MarketDataClient._detect_gaps(candles, 60)


def test_get_usage():
    async def run():
        def handler(request):
            assert request.url.path == "/v1/usage"
            assert request.headers["Authorization"] == (
                f"Bearer {API_KEY}"
            )

            return httpx.Response(
                200,
                json={
                    "plan": "free",
                    "planName": "Free",
                    "books": ["otc"],
                    "requests": {
                        "used": 2,
                        "quota": 200,
                        "remaining": 198,
                    },
                },
            )

        client, http_client = make_client(handler)

        try:
            result = await client.get_usage()

            assert result["plan"] == "free"
            assert result["requests"]["remaining"] == 198

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_venues():
    async def run():
        def handler(request):
            assert request.url.path == "/v1/venues"

            return httpx.Response(
                200,
                json={
                    "venues": [
                        {"id": "otc", "open": True},
                        {"id": "po_live", "open": False},
                    ]
                },
            )

        client, http_client = make_client(handler)

        try:
            result = await client.get_venues()

            assert len(result["venues"]) == 2
            assert result["venues"][0]["id"] == "otc"

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_symbols():
    async def run():
        def handler(request):
            assert request.url.path == "/v1/symbols"
            assert request.url.params["venue"] == "otc"

            return httpx.Response(
                200,
                json={
                    "venue": "otc",
                    "count": 2,
                    "symbols": [
                        {"symbol": "EURUSD_otc"},
                        {"symbol": "GBPUSD_otc"},
                    ],
                },
            )

        client, http_client = make_client(handler)

        try:
            result = await client.get_symbols("OTC")

            assert result["provider"] == "OTCHARTS"
            assert result["market"] == "OTC"
            assert result["venue"] == "otc"
            assert result["count"] == 2
            assert result["symbols"][0]["symbol"] == "EURUSD_otc"

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_candles_uses_correct_parameters():
    async def run():
        def handler(request):
            assert request.url.path == "/v1/candles"
            assert request.url.params["venue"] == "otc"
            assert request.url.params["symbol"] == "EURUSD_otc"
            assert request.url.params["tf"] == "60"
            assert request.url.params["limit"] == "2"

            return httpx.Response(
                200,
                json={
                    "symbol": "EURUSD_otc",
                    "candles": [
                        valid_candle(1700000060),
                        valid_candle(1700000000),
                    ],
                    "runs": 0,
                    "missingBars": 0,
                },
            )

        client, http_client = make_client(handler)

        try:
            result = await client.get_candles(
                symbol="EURUSD_otc",
                market="OTC",
                timeframe="1m",
                limit=2,
            )

            assert result["status"] == "SUCCESS"
            assert result["provider"] == "OTCHARTS"
            assert result["venue"] == "otc"
            assert result["count"] == 2
            assert result["signal_ready"] is False
            assert result["execution"] == "MANUAL_ONLY"

            assert (
                result["candles"][0]["time"]
                < result["candles"][1]["time"]
            )

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_candles_normal_market():
    async def run():
        def handler(request):
            assert request.url.params["venue"] == "po_live"

            return httpx.Response(
                200,
                json={
                    "candles": [
                        valid_candle(1700000000),
                    ],
                    "runs": 0,
                    "missingBars": 0,
                },
            )

        client, http_client = make_client(handler)

        try:
            result = await client.get_candles(
                symbol="EURUSD",
                market="NORMAL",
                limit=1,
            )

            assert result["market"] == "NORMAL"
            assert result["venue"] == "po_live"

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_candles_with_before_parameter():
    async def run():
        def handler(request):
            assert request.url.params["before"] == "1700000000"

            return httpx.Response(
                200,
                json={
                    "candles": [
                        valid_candle(1700000000),
                    ],
                    "runs": 0,
                    "missingBars": 0,
                },
            )

        client, http_client = make_client(handler)

        try:
            await client.get_candles(
                symbol="EURUSD_otc",
                before=1700000000,
                limit=1,
            )

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_candles_rejects_invalid_before():
    async def run():
        client = MarketDataClient(api_key=API_KEY)

        for value in (0, -1, True, "1700000000", 1.5):
            with pytest.raises(MarketDataError):
                await client.get_candles(
                    "EURUSD_otc",
                    before=value,
                )

    asyncio.run(run())


def test_get_candles_rejects_provider_gap_mismatch():
    async def run():
        def handler(request):
            return httpx.Response(
                200,
                json={
                    "candles": [
                        valid_candle(1700000000),
                        valid_candle(1700000060),
                    ],
                    "runs": 1,
                    "missingBars": 1,
                },
            )

        client, http_client = make_client(handler)

        try:
            with pytest.raises(
                MarketDataError,
                match="does not match",
            ):
                await client.get_candles(
                    "EURUSD_otc",
                    limit=2,
                )

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_get_candles_rejects_duplicate_timestamps():
    async def run():
        def handler(request):
            return httpx.Response(
                200,
                json={
                    "candles": [
                        valid_candle(1700000000),
                        valid_candle(1700000000),
                    ],
                    "runs": 0,
                    "missingBars": 0,
                },
            )

        client, http_client = make_client(handler)

        try:
            with pytest.raises(
                MarketDataError,
                match="Duplicate",
            ):
                await client.get_candles(
                    "EURUSD_otc",
                    limit=2,
                )

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_http_error_is_reported():
    async def run():
        def handler(request):
            return httpx.Response(
                402,
                json={"error": "Free API access is paused"},
            )

        client, http_client = make_client(handler)

        try:
            with pytest.raises(
                MarketDataError,
                match="HTTP 402",
            ):
                await client.get_usage()

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_invalid_json_is_reported():
    async def run():
        def handler(request):
            return httpx.Response(
                200,
                content=b"not-json",
                headers={"Content-Type": "application/json"},
            )

        client, http_client = make_client(handler)

        try:
            with pytest.raises(
                MarketDataError,
                match="Invalid JSON",
            ):
                await client.get_usage()

        finally:
            await http_client.aclose()

    asyncio.run(run())


def test_unexpected_response_type_is_reported():
    async def run():
        def handler(request):
            return httpx.Response(
                200,
                json=["unexpected", "list"],
            )

        client, http_client = make_client(handler)

        try:
            with pytest.raises(
                MarketDataError,
                match="Unexpected",
            ):
                await client.get_usage()

        finally:
            await http_client.aclose()

    asyncio.run(run())
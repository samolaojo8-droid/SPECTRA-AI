import asyncio
import json

import httpx
import pytest

from data.live_stream import LiveMarketStream, LiveStreamError


def make_stream_response(
    events,
    content_type="text/event-stream",
):
    """
    Build an SSE response for testing.

    Each event is a tuple:
        (event_name, payload)
    """

    lines = []

    for event_name, payload in events:
        if event_name:
            lines.append(f"event: {event_name}")

        lines.append(
            "data: " + json.dumps(payload)
        )

        lines.append("")

    content = "\n".join(lines).encode("utf-8")

    return httpx.Response(
        status_code=200,
        headers={
            "content-type": content_type,
        },
        content=content,
    )


def make_client(handler):
    transport = httpx.MockTransport(handler)

    return httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,
    )


def run_async(coroutine):
    return asyncio.run(coroutine)


def test_stream_initialization():
    stream = LiveMarketStream(
        stream_url="https://example.com/events",
        api_key="test-key",
        timeout=10,
    )

    assert stream.stream_url == "https://example.com/events"
    assert stream.api_key == "test-key"
    assert stream.timeout == 10


@pytest.mark.parametrize(
    "timeout",
    [0, -1, float("inf"), float("nan"), "10", True],
)
def test_invalid_timeout_rejected(timeout):
    with pytest.raises(ValueError):
        LiveMarketStream(
            stream_url="https://example.com/events",
            timeout=timeout,
        )


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/events",
        "example.com/events",
        "file:///events",
    ],
)
def test_invalid_stream_url_rejected(url):
    with pytest.raises(ValueError):
        LiveMarketStream(stream_url=url)


def test_missing_stream_url_rejected():
    stream = LiveMarketStream(stream_url="")

    async def scenario():
        with pytest.raises(
            LiveStreamError,
            match="SPECTRA_STREAM_URL",
        ):
            async for _ in stream.connect(
                symbols=["EURUSD"]
            ):
                pass

    run_async(scenario())


@pytest.mark.parametrize(
    "market",
    [
        "INVALID",
        "",
        "POCKET",
        None,
    ],
)
def test_invalid_market_rejected(market):
    with pytest.raises(ValueError):
        LiveMarketStream._normalize_market(market)


def test_market_normalization():
    assert (
        LiveMarketStream._normalize_market("normal")
        == "NORMAL"
    )

    assert (
        LiveMarketStream._normalize_market("otc")
        == "OTC"
    )


@pytest.mark.parametrize(
    "symbols",
    [
        [],
        None,
        ["EURUSD", ""],
        ["EURUSD", 123],
    ],
)
def test_invalid_symbols_rejected(symbols):
    with pytest.raises(ValueError):
        LiveMarketStream._normalize_symbols(symbols)


def test_symbols_are_normalized_and_deduplicated():
    result = LiveMarketStream._normalize_symbols(
        ["eurusd", "GBPUSD", "EURUSD"]
    )

    assert result == ["EURUSD", "GBPUSD"]


def test_price_validation():
    assert LiveMarketStream._validate_price("1.085") == 1.085


@pytest.mark.parametrize(
    "price",
    [
        None,
        0,
        -1,
        float("inf"),
        float("nan"),
        True,
        "invalid",
    ],
)
def test_invalid_price_rejected(price):
    with pytest.raises(LiveStreamError):
        LiveMarketStream._validate_price(price)


def test_timestamp_validation():
    assert (
        LiveMarketStream._validate_timestamp(1700000000)
        == 1700000000
    )


@pytest.mark.parametrize(
    "timestamp",
    [
        None,
        0,
        -1,
        float("inf"),
        float("nan"),
        True,
        "1700000000",
    ],
)
def test_invalid_timestamp_rejected(timestamp):
    with pytest.raises(LiveStreamError):
        LiveMarketStream._validate_timestamp(timestamp)


def test_normalize_valid_tick():
    stream = LiveMarketStream(
        stream_url="https://example.com/events"
    )

    result = stream._normalize_event(
        event_name="tick",
        payload={
            "symbol": "EURUSD",
            "price": 1.085,
            "time": 1700000000,
        },
        requested_market="NORMAL",
        allowed_symbols={"EURUSD"},
    )

    assert result["event"] == "tick"
    assert result["symbol"] == "EURUSD"
    assert result["market"] == "NORMAL"
    assert result["price"] == 1.085
    assert result["time"] == 1700000000


def test_normalize_tick_with_timestamp_alias():
    stream = LiveMarketStream(
        stream_url="https://example.com/events"
    )

    result = stream._normalize_event(
        event_name="message",
        payload={
            "asset": "EURUSD",
            "price": 1.085,
            "timestamp": 1700000000,
        },
        requested_market="NORMAL",
        allowed_symbols={"EURUSD"},
    )

    assert result["event"] == "tick"
    assert result["symbol"] == "EURUSD"


def test_non_tick_event_is_preserved():
    stream = LiveMarketStream(
        stream_url="https://example.com/events"
    )

    result = stream._normalize_event(
        event_name="connected",
        payload={
            "message": "Stream connected",
        },
        requested_market="NORMAL",
        allowed_symbols={"EURUSD"},
    )

    assert result["event"] == "connected"
    assert result["market"] == "NORMAL"
    assert result["raw"]["message"] == "Stream connected"


def test_unexpected_symbol_rejected():
    stream = LiveMarketStream(
        stream_url="https://example.com/events"
    )

    with pytest.raises(
        LiveStreamError,
        match="Unexpected symbol",
    ):
        stream._normalize_event(
            event_name="tick",
            payload={
                "symbol": "GBPUSD",
                "price": 1.25,
                "time": 1700000000,
            },
            requested_market="NORMAL",
            allowed_symbols={"EURUSD"},
        )


def test_market_mismatch_rejected():
    stream = LiveMarketStream(
        stream_url="https://example.com/events"
    )

    with pytest.raises(
        LiveStreamError,
        match="does not match",
    ):
        stream._normalize_event(
            event_name="tick",
            payload={
                "symbol": "EURUSD",
                "market": "OTC",
                "price": 1.085,
                "time": 1700000000,
            },
            requested_market="NORMAL",
            allowed_symbols={"EURUSD"},
        )


def test_stream_connect_receives_tick():
    async def scenario():
        response = make_stream_response([
            (
                "tick",
                {
                    "symbol": "EURUSD",
                    "price": 1.085,
                    "time": 1700000000,
                },
            )
        ])

        def handler(request):
            assert request.url.path == "/events"
            assert request.url.params["symbols"] == "EURUSD"
            assert request.url.params["market"] == "NORMAL"
            assert request.headers["accept"] == "text/event-stream"

            return response

        client = make_client(handler)

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        results = []

        async for event in stream.connect(
            symbols=["EURUSD"],
            market="NORMAL",
        ):
            results.append(event)

        await client.aclose()

        assert len(results) == 1
        assert results[0]["event"] == "tick"
        assert results[0]["symbol"] == "EURUSD"
        assert results[0]["price"] == 1.085

    run_async(scenario())


def test_stream_uses_custom_query_parameters():
    async def scenario():
        response = make_stream_response([
            (
                "connected",
                {"message": "ready"},
            )
        ])

        def handler(request):
            assert request.url.params["instrument"] == "EURUSD"
            assert request.url.params["feed"] == "demo"

            return response

        client = make_client(handler)

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        results = []

        async for event in stream.connect(
            symbols=["EURUSD"],
            market="NORMAL",
            params={
                "instrument": "EURUSD",
                "feed": "demo",
            },
        ):
            results.append(event)

        await client.aclose()

        assert results[0]["event"] == "connected"

    run_async(scenario())


def test_stream_sends_bearer_api_key():
    async def scenario():
        response = make_stream_response([
            (
                "connected",
                {"message": "ready"},
            )
        ])

        def handler(request):
            assert (
                request.headers["authorization"]
                == "Bearer secret-key"
            )

            return response

        client = make_client(handler)

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            api_key="secret-key",
            http_client=client,
        )

        async for _ in stream.connect(
            symbols=["EURUSD"]
        ):
            pass

        await client.aclose()

    run_async(scenario())


def test_stream_rejects_invalid_json():
    async def scenario():
        response = httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
            },
            content=b"event: tick\ndata: {invalid-json}\n\n",
        )

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        with pytest.raises(
            LiveStreamError,
            match="invalid JSON",
        ):
            async for _ in stream.connect(
                symbols=["EURUSD"]
            ):
                pass

        await client.aclose()

    run_async(scenario())


def test_stream_rejects_non_json_object():
    async def scenario():
        response = httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
            },
            content=b"event: tick\ndata: [1, 2, 3]\n\n",
        )

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        with pytest.raises(
            LiveStreamError,
            match="JSON object",
        ):
            async for _ in stream.connect(
                symbols=["EURUSD"]
            ):
                pass

        await client.aclose()

    run_async(scenario())


def test_stream_rejects_wrong_content_type():
    async def scenario():
        response = make_stream_response(
            [],
            content_type="application/json",
        )

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        with pytest.raises(
            LiveStreamError,
            match="SSE response",
        ):
            async for _ in stream.connect(
                symbols=["EURUSD"]
            ):
                pass

        await client.aclose()

    run_async(scenario())


def test_stream_handles_http_error():
    async def scenario():
        response = httpx.Response(
            401,
            request=httpx.Request(
                "GET",
                "https://example.com/events",
            ),
        )

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        with pytest.raises(
            LiveStreamError,
            match="HTTP 401",
        ):
            async for _ in stream.connect(
                symbols=["EURUSD"]
            ):
                pass

        await client.aclose()

    run_async(scenario())


def test_stream_handles_connection_failure():
    async def scenario():
        def handler(request):
            raise httpx.ConnectError(
                "Connection failed",
                request=request,
            )

        client = make_client(handler)

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        with pytest.raises(
            LiveStreamError,
            match="Unable to connect",
        ):
            async for _ in stream.connect(
                symbols=["EURUSD"]
            ):
                pass

        await client.aclose()

    run_async(scenario())


def test_stream_processes_multiple_events():
    async def scenario():
        response = make_stream_response([
            (
                "tick",
                {
                    "symbol": "EURUSD",
                    "price": 1.085,
                    "time": 1700000000,
                },
            ),
            (
                "tick",
                {
                    "symbol": "EURUSD",
                    "price": 1.086,
                    "time": 1700000060,
                },
            ),
        ])

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        results = []

        async for event in stream.connect(
            symbols=["EURUSD"]
        ):
            results.append(event)

        await client.aclose()

        assert len(results) == 2
        assert results[0]["price"] == 1.085
        assert results[1]["price"] == 1.086

    run_async(scenario())


def test_stream_ignores_sse_comments():
    async def scenario():
        content = (
            b": keepalive\n"
            b"event: tick\n"
            b'data: {"symbol":"EURUSD","price":1.085,"time":1700000000}\n'
            b"\n"
        )

        response = httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
            },
            content=content,
        )

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        results = []

        async for event in stream.connect(
            symbols=["EURUSD"]
        ):
            results.append(event)

        await client.aclose()

        assert len(results) == 1
        assert results[0]["event"] == "tick"

    run_async(scenario())


def test_stream_processes_final_event_without_blank_line():
    async def scenario():
        content = (
            b"event: tick\n"
            b'data: {"symbol":"EURUSD","price":1.085,"time":1700000000}'
        )

        response = httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
            },
            content=content,
        )

        client = make_client(
            lambda request: response
        )

        stream = LiveMarketStream(
            stream_url="https://example.com/events",
            http_client=client,
        )

        results = []

        async for event in stream.connect(
            symbols=["EURUSD"]
        ):
            results.append(event)

        await client.aclose()

        assert len(results) == 1
        assert results[0]["symbol"] == "EURUSD"

    run_async(scenario())
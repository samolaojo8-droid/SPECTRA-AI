import asyncio

import pytest

from scripts.pocket_option_demo_backtest import fetch_paginated_candles


def make_candle(timestamp):
    price = 1.1000 + timestamp / 10_000_000
    return {
        "time": timestamp,
        "open": price,
        "high": price + 0.0002,
        "low": price - 0.0002,
        "close": price + 0.0001,
        "volume": 10,
    }


class PagedClient:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    async def get_candles(self, **kwargs):
        self.calls.append(kwargs)
        if not self.pages:
            return {"status": "SUCCESS", "provider": "pocket-option", "candles": []}
        return {
            "status": "SUCCESS",
            "provider": "pocket-option",
            "candles": self.pages.pop(0),
        }

    @staticmethod
    def _detect_gaps(candles, timeframe_seconds):
        return {
            "runs": sum(
                1 for left, right in zip(candles, candles[1:])
                if right["time"] - left["time"] > timeframe_seconds
            ),
            "missingBars": sum(
                max(0, (right["time"] - left["time"]) // timeframe_seconds - 1)
                for left, right in zip(candles, candles[1:])
            ),
        }


def run(coro):
    return asyncio.run(coro)


def test_fetch_paginated_candles_combines_older_pages_in_order():
    async def scenario():
        client = PagedClient([
            [make_candle(300), make_candle(240), make_candle(180)],
            [make_candle(120), make_candle(60)],
        ])

        result = await fetch_paginated_candles(
            client, "EURUSD", "OTC", "1m", 5
        )

        assert [row["time"] for row in result["candles"]] == [
            60, 120, 180, 240, 300
        ]
        assert result["count"] == 5
        assert result["pages_fetched"] == 2
        assert result["gaps"] == {"runs": 0, "missingBars": 0}
        assert client.calls[0]["before"] is None
        assert client.calls[1]["before"] == 179

    run(scenario())


def test_fetch_paginated_candles_rejects_repeated_page():
    async def scenario():
        repeated = [
            make_candle(300),
            make_candle(240),
            make_candle(180),
        ]
        client = PagedClient([repeated, repeated])

        with pytest.raises(RuntimeError, match="sample incomplete"):
            await fetch_paginated_candles(
                client, "EURUSD", "OTC", "1m", 5
            )

    run(scenario())


def test_fetch_paginated_candles_rejects_partial_history():
    async def scenario():
        client = PagedClient([[make_candle(120), make_candle(60)]])

        with pytest.raises(RuntimeError, match="requested 5, received 2"):
            await fetch_paginated_candles(
                client, "EURUSD", "OTC", "1m", 5
            )

    run(scenario())



def test_fetch_paginated_candles_retries_transient_connection_error(monkeypatch):
    async def scenario():
        client = PagedClient([
            [make_candle(300), make_candle(240), make_candle(180)],
            [make_candle(120), make_candle(60)],
        ])
        original = client.get_candles
        attempts = {"count": 0}

        async def flaky_get_candles(**kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise ConnectionError("WebSocket HTTP 500 handshake failure")
            return await original(**kwargs)

        client.get_candles = flaky_get_candles
        async def no_wait(_seconds):
            return None

        monkeypatch.setattr("scripts.pocket_option_demo_backtest.asyncio.sleep", no_wait)
        result = await fetch_paginated_candles(
            client, "EURUSD", "NORMAL", "1m", 5,
            max_request_attempts=3,
        )

        assert result["count"] == 5
        assert result["pages_fetched"] == 2
        assert attempts["count"] == 3

    run(scenario())


def test_fetch_paginated_candles_does_not_retry_non_connection_errors(monkeypatch):
    async def scenario():
        client = PagedClient([])
        attempts = {"count": 0}

        async def invalid_request(**kwargs):
            attempts["count"] += 1
            raise ValueError("Invalid symbol")

        client.get_candles = invalid_request
        with pytest.raises(ValueError, match="Invalid symbol"):
            await fetch_paginated_candles(
                client, "EURUSD", "NORMAL", "1m", 5,
                max_request_attempts=4,
            )
        assert attempts["count"] == 1

    run(scenario())

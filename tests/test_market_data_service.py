import asyncio

import pytest

from services.market_data_service import (
    MarketDataService,
    MarketDataServiceError,
)


class MockPersistentStream:

    def __init__(self, candles=None, error=None, block=False):
        self.candles = candles or []
        self.error = error
        self.block = block
        self.closed = False

        self.status = {
            "running": False,
            "candles_received": 0,
            "candles_saved": 0,
            "duplicates": 0,
            "persistence_errors": 0,
            "market": "NORMAL",
            "timeframe": "1m",
        }

        self.started_event = asyncio.Event()

    async def run(self):
        self.status["running"] = True
        self.started_event.set()

        try:
            for candle in self.candles:
                await asyncio.sleep(0)

                self.status["candles_received"] += 1
                self.status["candles_saved"] += 1

                yield candle

            if self.error:
                raise self.error

            if self.block:
                await asyncio.Event().wait()

        finally:
            self.status["running"] = False

    def get_status(self):
        return dict(self.status)

    def close(self):
        self.closed = True


def make_candle(
    symbol="EURUSD",
    timestamp=1700000040,
):
    return {
        "symbol": symbol,
        "market": "NORMAL",
        "timeframe": "1m",
        "time": timestamp,
        "open": 1.1000,
        "high": 1.1050,
        "low": 1.0950,
        "close": 1.1020,
        "volume": 100,
        "complete": True,
    }


class TestMarketDataService:

    def test_initialization(self):
        stream = MockPersistentStream()

        service = MarketDataService(stream)

        assert service.running is False
        assert service.task is None
        assert service.candles_processed == 0

    def test_missing_stream_is_rejected(self):
        with pytest.raises(MarketDataServiceError):
            MarketDataService(None)

    def test_start_service(self):
        async def scenario():
            stream = MockPersistentStream()
            service = MarketDataService(stream)

            result = await service.start()

            assert result["running"] is True
            assert result["service"] == "SPECTRA-MARKET-DATA"

            await service.stop()

        asyncio.run(scenario())

    def test_service_processes_candles(self):
        async def scenario():
            stream = MockPersistentStream([
                make_candle(timestamp=1700000040),
                make_candle(timestamp=1700000100),
            ])

            service = MarketDataService(stream)

            await service.start()
            result = await service.wait()

            assert result["running"] is False
            assert result["candles_processed"] == 2
            assert result["last_candle"]["symbol"] == "EURUSD"
            assert result["last_candle"]["close"] == 1.1020

        asyncio.run(scenario())

    def test_service_rejects_duplicate_start(self):
        async def scenario():
            stream = MockPersistentStream(block=True)
            service = MarketDataService(stream)

            await service.start()

            with pytest.raises(MarketDataServiceError):
                await service.start()

            await service.stop()

        asyncio.run(scenario())

    def test_service_stops_cleanly(self):
        async def scenario():
            stream = MockPersistentStream(block=True)
            service = MarketDataService(stream)

            await service.start()

            await stream.started_event.wait()

            result = await service.stop()

            assert result["running"] is False
            assert service.running is False
            assert service.stopped_at is not None

        asyncio.run(scenario())

    def test_service_records_stream_error(self):
        async def scenario():
            stream = MockPersistentStream(
                error=RuntimeError("Connection lost")
            )

            service = MarketDataService(stream)

            await service.start()
            result = await service.wait()

            assert result["running"] is False
            assert result["last_error"] is not None
            assert "Connection lost" in result["last_error"]

        asyncio.run(scenario())

    def test_service_status_contains_stream_status(self):
        async def scenario():
            stream = MockPersistentStream()
            service = MarketDataService(stream)

            await service.start()
            result = await service.wait()

            assert "stream" in result
            assert result["stream"]["market"] == "NORMAL"
            assert result["stream"]["timeframe"] == "1m"

        asyncio.run(scenario())

    def test_wait_without_start(self):
        async def scenario():
            service = MarketDataService(
                MockPersistentStream()
            )

            result = await service.wait()

            assert result["running"] is False
            assert result["candles_processed"] == 0

        asyncio.run(scenario())

    def test_close_repository_resources(self):
        async def scenario():
            stream = MockPersistentStream()
            service = MarketDataService(stream)

            service.close()

            assert stream.closed is True

        asyncio.run(scenario())

    def test_close_while_running_is_rejected(self):
        async def scenario():
            stream = MockPersistentStream(block=True)
            service = MarketDataService(stream)

            await service.start()
            await stream.started_event.wait()

            with pytest.raises(MarketDataServiceError):
                service.close()

            await service.stop()
            service.close()

            assert stream.closed is True

        asyncio.run(scenario())

    def test_service_can_restart_after_completion(self):
        async def scenario():
            stream = MockPersistentStream()
            service = MarketDataService(stream)

            await service.start()
            first_result = await service.wait()

            assert first_result["running"] is False

            await service.start()
            second_result = await service.wait()

            assert second_result["running"] is False
            assert second_result["candles_processed"] == 0

        asyncio.run(scenario())
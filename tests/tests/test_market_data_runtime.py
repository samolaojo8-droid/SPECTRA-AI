import asyncio

import pytest

from services.market_data_runtime import (
    MarketDataRuntime,
    MarketDataRuntimeError,
)


class MockCoordinator:

    def __init__(self, candles=None, block=False):
        self.candles = candles or []
        self.market = "NORMAL"
        self.timeframe = "1m"
        self.block = block
        self.started = asyncio.Event()

    async def run(self):
        self.started.set()

        for candle in self.candles:
            await asyncio.sleep(0)
            yield candle

        if self.block:
            await asyncio.Event().wait()


class MockRepository:

    def __init__(self):
        self.saved = []
        self.closed = False

    def save_candle(self, candle):
        self.saved.append(candle)
        return {"status": "SUCCESS"}

    def close(self):
        self.closed = True


def make_candle(timestamp=1700000040):
    return {
        "symbol": "EURUSD",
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


class TestMarketDataRuntime:

    def test_initialization(self):
        runtime = MarketDataRuntime(
            coordinator=MockCoordinator(),
            repository=MockRepository(),
        )

        assert runtime.closed is False
        assert runtime.service.running is False

    def test_missing_coordinator_is_rejected(self):
        with pytest.raises(MarketDataRuntimeError):
            MarketDataRuntime(
                coordinator=None,
                repository=MockRepository(),
            )

    def test_start_runtime(self):
        async def scenario():
            runtime = MarketDataRuntime(
                MockCoordinator(block=True),
                MockRepository(),
            )

            result = await runtime.start()

            assert result["running"] is True

            await runtime.stop()
            runtime.close()

        asyncio.run(scenario())

    def test_runtime_processes_and_saves_candles(self):
        async def scenario():
            repository = MockRepository()

            runtime = MarketDataRuntime(
                MockCoordinator([
                    make_candle(1700000040),
                    make_candle(1700000100),
                ]),
                repository,
            )

            await runtime.start()
            result = await runtime.wait()

            assert result["running"] is False
            assert result["candles_processed"] == 2
            assert len(repository.saved) == 2

            runtime.close()

        asyncio.run(scenario())

    def test_stop_runtime(self):
        async def scenario():
            runtime = MarketDataRuntime(
                MockCoordinator(block=True),
                MockRepository(),
            )

            await runtime.start()

            await runtime.service.persistent_stream.coordinator.started.wait()

            result = await runtime.stop()

            assert result["running"] is False

            runtime.close()

        asyncio.run(scenario())

    def test_runtime_status(self):
        async def scenario():
            runtime = MarketDataRuntime(
                MockCoordinator(),
                MockRepository(),
            )

            status = runtime.get_status()

            assert status["runtime"] == "SPECTRA-MARKET-RUNTIME"
            assert status["closed"] is False
            assert "service" in status

            runtime.close()

        asyncio.run(scenario())

    def test_close_releases_repository(self):
        repository = MockRepository()

        runtime = MarketDataRuntime(
            MockCoordinator(),
            repository,
        )

        runtime.close()

        assert repository.closed is True
        assert runtime.closed is True

    def test_close_is_idempotent(self):
        repository = MockRepository()

        runtime = MarketDataRuntime(
            MockCoordinator(),
            repository,
        )

        runtime.close()
        runtime.close()

        assert repository.closed is True

    def test_cannot_start_after_close(self):
        async def scenario():
            runtime = MarketDataRuntime(
                MockCoordinator(),
                MockRepository(),
            )

            runtime.close()

            with pytest.raises(MarketDataRuntimeError):
                await runtime.start()

        asyncio.run(scenario())

    def test_cannot_close_while_running(self):
        async def scenario():
            runtime = MarketDataRuntime(
                MockCoordinator(block=True),
                MockRepository(),
            )

            await runtime.start()

            with pytest.raises(MarketDataRuntimeError):
                runtime.close()

            await runtime.stop()
            runtime.close()

        asyncio.run(scenario())

    def test_runtime_can_restart_after_normal_completion(self):
        async def scenario():
            runtime = MarketDataRuntime(
                MockCoordinator([make_candle()]),
                MockRepository(),
            )

            await runtime.start()
            first = await runtime.wait()

            assert first["running"] is False

            await runtime.start()
            second = await runtime.wait()

            assert second["running"] is False

            runtime.close()

        asyncio.run(scenario())
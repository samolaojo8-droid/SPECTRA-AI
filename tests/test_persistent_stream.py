import asyncio

import pytest

from data.persistent_stream import (
    PersistentStream,
    PersistentStreamError,
)

from database.candle_repository import CandleRepository


class MockCoordinator:

    def __init__(
        self,
        candles=None,
        market="NORMAL",
        timeframe="1m",
        error=None,
    ):
        self.candles = candles or []
        self.market = market
        self.timeframe = timeframe
        self.error = error

    async def run(self):
        for candle in self.candles:
            yield candle

        if self.error:
            raise self.error


class MockRepository:

    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error
        self.saved = []
        self.closed = False

    def save_candle(self, candle):
        if self.error:
            raise self.error

        self.saved.append(candle)

        if self.results:
            return self.results.pop(0)

        return {"status": "SUCCESS"}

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


def collect_stream(stream):
    async def collect():
        return [
            candle
            async for candle in stream.run()
        ]

    return asyncio.run(collect())


class TestPersistentStream:

    def test_initialization(self):
        coordinator = MockCoordinator()
        repository = MockRepository()

        stream = PersistentStream(
            coordinator=coordinator,
            repository=repository,
        )

        assert stream.running is False
        assert stream.candles_received == 0
        assert stream.candles_saved == 0

    def test_missing_coordinator_is_rejected(self):
        repository = MockRepository()

        with pytest.raises(PersistentStreamError):
            PersistentStream(
                coordinator=None,
                repository=repository,
            )

    def test_saves_completed_candles(self):
        candles = [
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
        ]

        coordinator = MockCoordinator(candles)
        repository = MockRepository()

        stream = PersistentStream(
            coordinator,
            repository,
        )

        received = collect_stream(stream)

        assert len(received) == 2
        assert len(repository.saved) == 2
        assert stream.candles_saved == 2
        assert stream.candles_received == 2

    def test_duplicate_candles_are_counted(self):
        candles = [
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
        ]

        repository = MockRepository(
            results=[
                {"status": "SUCCESS"},
                {"status": "DUPLICATE"},
            ]
        )

        stream = PersistentStream(
            MockCoordinator(candles),
            repository,
        )

        collect_stream(stream)

        assert stream.candles_saved == 1
        assert stream.duplicates == 1

    def test_repository_failure_stops_stream(self):
        repository = MockRepository(
            error=RuntimeError("Database unavailable")
        )

        stream = PersistentStream(
            MockCoordinator([make_candle()]),
            repository,
        )

        with pytest.raises(PersistentStreamError):
            collect_stream(stream)

        assert stream.persistence_errors == 1
        assert stream.running is False

    def test_invalid_candle_is_rejected(self):
        invalid_candle = {
            "symbol": "EURUSD",
            "market": "NORMAL",
        }

        stream = PersistentStream(
            MockCoordinator([invalid_candle]),
            MockRepository(),
        )

        with pytest.raises(PersistentStreamError):
            collect_stream(stream)

        assert stream.running is False

    def test_missing_market_and_timeframe_use_coordinator_defaults(self):
        candle = make_candle()

        candle.pop("market")
        candle.pop("timeframe")

        coordinator = MockCoordinator(
            [candle],
            market="OTC",
            timeframe="5m",
        )

        repository = MockRepository()

        stream = PersistentStream(
            coordinator,
            repository,
        )

        received = collect_stream(stream)

        assert received[0]["market"] == "OTC"
        assert received[0]["timeframe"] == "5m"

    def test_stream_status(self):
        stream = PersistentStream(
            MockCoordinator([make_candle()]),
            MockRepository(),
        )

        collect_stream(stream)

        status = stream.get_status()

        assert status["running"] is False
        assert status["candles_received"] == 1
        assert status["candles_saved"] == 1
        assert status["persistence_errors"] == 0
        assert status["market"] == "NORMAL"
        assert status["timeframe"] == "1m"

    def test_stream_resets_running_flag_after_completion(self):
        stream = PersistentStream(
            MockCoordinator([make_candle()]),
            MockRepository(),
        )

        collect_stream(stream)

        assert stream.running is False

    def test_coordinator_error_is_wrapped(self):
        coordinator = MockCoordinator(
            error=RuntimeError("Stream disconnected")
        )

        stream = PersistentStream(
            coordinator,
            MockRepository(),
        )

        with pytest.raises(PersistentStreamError):
            collect_stream(stream)

        assert stream.running is False

    def test_close_closes_repository(self):
        repository = MockRepository()

        stream = PersistentStream(
            MockCoordinator(),
            repository,
        )

        stream.close()

        assert repository.closed is True

    def test_unexpected_repository_status_is_rejected(self):
        repository = MockRepository(
            results=[
                {"status": "UNKNOWN"}
            ]
        )

        stream = PersistentStream(
            MockCoordinator([make_candle()]),
            repository,
        )

        with pytest.raises(PersistentStreamError):
            collect_stream(stream)

        assert stream.persistence_errors == 1

    def test_replayed_candle_after_stream_restart_is_not_duplicated(
        self,
        tmp_path,
    ):
        database_path = tmp_path / "replay_test.db"

        repository = CandleRepository(
            database_url=f"sqlite:///{database_path}"
        )

        candle = make_candle()

        try:
            # First stream session saves the candle.
            first_stream = PersistentStream(
                MockCoordinator([candle]),
                repository,
            )

            collect_stream(first_stream)

            assert repository.count_candles() == 1

            # Simulate a restart and replay of the same candle.
            second_stream = PersistentStream(
                MockCoordinator([candle]),
                repository,
            )

            collect_stream(second_stream)

            assert second_stream.candles_received == 1
            assert second_stream.candles_saved == 0
            assert second_stream.duplicates == 1
            assert repository.count_candles() == 1

        finally:
            repository.close()
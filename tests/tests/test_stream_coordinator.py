import asyncio

import pytest

from data.live_stream import LiveStreamError
from data.stream_coordinator import StreamCoordinator, StreamCoordinatorError


def candle_event(timestamp=1700000040, symbol="EURUSD", market="NORMAL", timeframe="1m"):
    return {
        "event": "candle",
        "provider": "BinaryOptionsToolsV2",
        "symbol": symbol,
        "market": market,
        "timeframe": timeframe,
        "time": timestamp,
        "open": 1.100,
        "high": 1.102,
        "low": 1.099,
        "close": 1.101,
        "volume": 10,
        "complete": True,
    }


class MockStream:
    def __init__(self, sessions=None):
        self.sessions = list(sessions or [{"events": [candle_event()]}])
        self.calls = 0
        self.params = None
        self.started = asyncio.Event()

    async def connect(self, symbols, market="NORMAL", params=None):
        self.calls += 1
        self.params = params
        self.started.set()
        session = self.sessions.pop(0) if self.sessions else {"events": []}
        for event in session.get("events", []):
            yield event
        if session.get("error"):
            raise session["error"]


def run(coro):
    return asyncio.run(coro)


def test_coordinator_configuration_validation():
    with pytest.raises(ValueError):
        StreamCoordinator(market="INVALID")
    with pytest.raises(ValueError):
        StreamCoordinator(timeframe="7m")
    with pytest.raises(ValueError):
        StreamCoordinator(max_reconnect_attempts=-1)


def test_processes_provider_candle_directly():
    coordinator = StreamCoordinator(market="NORMAL", timeframe="1m")
    result = coordinator.process_event(candle_event())
    assert result["symbol"] == "EURUSD"
    assert result["close"] == 1.101
    assert result["complete"] is True
    assert coordinator.completed_candles == 1
    assert coordinator.received_candles == 1


def test_ignores_non_candle_events_without_making_ticks():
    coordinator = StreamCoordinator()
    assert coordinator.process_event({"event": "heartbeat"}) is None
    status = coordinator.get_status()
    assert status["ignored_events"] == 1
    assert status["received_candles"] == 0
    assert "received_ticks" not in status


@pytest.mark.parametrize("changes", [
    {"market": "OTC"},
    {"timeframe": "5m"},
    {"complete": False},
    {"close": float("nan")},
    {"symbol": ""},
    {"time": 1700000000},
])
def test_rejects_invalid_or_mismatched_candles(changes):
    coordinator = StreamCoordinator(market="NORMAL", timeframe="1m")
    event = candle_event()
    event.update(changes)
    with pytest.raises(StreamCoordinatorError):
        coordinator.process_event(event)
    assert coordinator.rejected_candles == 1


def test_run_passes_timeframe_and_yields_candles():
    async def scenario():
        stream = MockStream([{"events": [candle_event()]}])
        coordinator = StreamCoordinator(stream=stream, timeframe="1m")
        output = []
        async for item in coordinator.run(["eurusd", "EURUSD"], params={"source": "demo"}):
            output.append(item)
        assert len(output) == 1
        assert stream.params == {"source": "demo", "timeframe": "1m"}
        assert coordinator.get_status()["symbols"] == ["EURUSD"]
        assert coordinator.running is False
    run(scenario())


def test_reconnects_after_provider_stream_error():
    async def scenario():
        stream = MockStream([
            {"events": [], "error": LiveStreamError("connection interrupted")},
            {"events": [candle_event(1700000100)]},
        ])
        coordinator = StreamCoordinator(
            stream=stream,
            max_reconnect_attempts=1,
            retry_initial_delay=0,
            retry_max_delay=0,
        )
        results = []
        async for item in coordinator.run(["EURUSD"]):
            results.append(item)
        assert stream.calls == 2
        assert len(results) == 1
        status = coordinator.get_status()
        assert status["connection_attempts"] == 2
        assert status["reconnections"] == 1
        assert status["connection_failures"] == 1
    run(scenario())


def test_retry_limit_is_enforced():
    async def scenario():
        stream = MockStream([
            {"error": LiveStreamError("first")},
            {"error": LiveStreamError("second")},
        ])
        coordinator = StreamCoordinator(
            stream=stream,
            max_reconnect_attempts=1,
            retry_initial_delay=0,
            retry_max_delay=0,
        )
        with pytest.raises(LiveStreamError):
            async for _ in coordinator.run(["EURUSD"]):
                pass
        assert stream.calls == 2
        assert coordinator.running is False
    run(scenario())


def test_clean_close_reconnects_only_when_configured():
    async def scenario():
        stream = MockStream([{"events": []}, {"events": [candle_event()]}])
        coordinator = StreamCoordinator(
            stream=stream,
            max_reconnect_attempts=1,
            retry_initial_delay=0,
            retry_max_delay=0,
            reconnect_on_clean_close=True,
        )
        results = []
        async for item in coordinator.run(["EURUSD"]):
            results.append(item)
        assert stream.calls == 2
        assert len(results) == 1
    run(scenario())


def test_concurrent_run_is_rejected():
    async def scenario():
        coordinator = StreamCoordinator()
        coordinator.running = True
        with pytest.raises(StreamCoordinatorError, match="already running"):
            async for _ in coordinator.run(["EURUSD"]):
                pass
        coordinator.running = False
    run(scenario())


def test_cancellation_resets_running_state():
    async def scenario():
        class BlockingStream:
            async def connect(self, symbols, market="NORMAL", params=None):
                await asyncio.Event().wait()
                if False:
                    yield None
        coordinator = StreamCoordinator(
            stream=BlockingStream(),
            max_reconnect_attempts=2,
            retry_initial_delay=0,
            retry_max_delay=0,
        )
        async def consume():
            async for _ in coordinator.run(["EURUSD"]):
                pass
        task = asyncio.create_task(consume())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert coordinator.running is False
    run(scenario())


def test_reset_clears_counters_and_refuses_while_running():
    coordinator = StreamCoordinator()
    coordinator.process_event(candle_event())
    coordinator.reset()
    assert coordinator.get_status()["completed_candles"] == 0
    coordinator.running = True
    with pytest.raises(StreamCoordinatorError):
        coordinator.reset()

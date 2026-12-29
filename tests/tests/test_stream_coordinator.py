import asyncio

import pytest

from data.stream_coordinator import (
    StreamCoordinator,
    StreamCoordinatorError,
)

from data.live_stream import LiveStreamError


class MockStream:

    def __init__(self, events=None, error=None):
        self.events = events or []
        self.error = error
        self.received_symbols = None
        self.received_market = None
        self.received_params = None
        self.connection_count = 0

    async def connect(
        self,
        symbols,
        market="NORMAL",
        params=None,
    ):
        self.connection_count += 1

        self.received_symbols = symbols
        self.received_market = market
        self.received_params = params

        for event in self.events:
            yield event

        if self.error:
            raise self.error


class SequenceMockStream:

    def __init__(self, sessions):
        self.sessions = list(sessions)
        self.connection_count = 0
        self.received_symbols = None
        self.received_market = None
        self.received_params = None

    async def connect(
        self,
        symbols,
        market="NORMAL",
        params=None,
    ):
        self.connection_count += 1

        self.received_symbols = symbols
        self.received_market = market
        self.received_params = params

        if not self.sessions:
            return

        session = self.sessions.pop(0)

        for event in session.get("events", []):
            yield event

        error = session.get("error")

        if error is not None:
            raise error


class BlockingMockStream:

    def __init__(self):
        self.started = asyncio.Event()
        self.connection_count = 0

    async def connect(
        self,
        symbols,
        market="NORMAL",
        params=None,
    ):
        self.connection_count += 1
        self.started.set()

        await asyncio.Event().wait()

        if False:
            yield None


def run_async(coroutine):
    return asyncio.run(coroutine)


def make_tick(
    symbol="EURUSD",
    market="NORMAL",
    price=1.085,
    timestamp=1700000000,
):
    return {
        "event": "tick",
        "symbol": symbol,
        "market": market,
        "price": price,
        "time": timestamp,
    }


def make_coordinator(
    events=None,
    market="NORMAL",
    **kwargs,
):
    stream = MockStream(events=events)

    coordinator = StreamCoordinator(
        stream=stream,
        market=market,
        timeframe="1m",
        **kwargs,
    )

    return coordinator, stream


def make_recovery_coordinator(
    sessions,
    market="NORMAL",
    **kwargs,
):
    stream = SequenceMockStream(sessions)

    configuration = {
        "max_reconnect_attempts": 2,
        "retry_initial_delay": 0,
        "retry_max_delay": 0,
    }

    configuration.update(kwargs)

    coordinator = StreamCoordinator(
        stream=stream,
        market=market,
        timeframe="1m",
        **configuration,
    )

    return coordinator, stream


# =========================================================
# BASIC INITIALIZATION
# =========================================================


def test_coordinator_initialization():
    coordinator, _ = make_coordinator()

    assert coordinator.market == "NORMAL"
    assert coordinator.timeframe == "1m"
    assert coordinator.running is False
    assert coordinator.builders == {}


@pytest.mark.parametrize(
    "market,timeframe",
    [
        ("INVALID", "1m"),
        ("NORMAL", "10m"),
        ("", "1m"),
    ],
)
def test_invalid_configuration_rejected(market, timeframe):
    with pytest.raises(ValueError):
        StreamCoordinator(
            stream=MockStream(),
            market=market,
            timeframe=timeframe,
        )


# =========================================================
# EVENT PROCESSING
# =========================================================


def test_non_tick_event_is_ignored():
    coordinator, _ = make_coordinator()

    result = coordinator.process_event({
        "event": "connected",
        "message": "ready",
    })

    assert result is None
    assert coordinator.ignored_events == 1
    assert coordinator.received_events == 1


def test_valid_tick_creates_builder():
    coordinator, _ = make_coordinator()

    result = coordinator.process_event(make_tick())

    assert result is None
    assert "EURUSD" in coordinator.builders
    assert coordinator.received_ticks == 1


def test_completed_candle_is_returned():
    coordinator, _ = make_coordinator()

    coordinator.process_event(
        make_tick(timestamp=1700000000)
    )

    result = coordinator.process_event(
        make_tick(timestamp=1700000060)
    )

    assert result is not None
    assert result["symbol"] == "EURUSD"
    assert result["complete"] is True
    assert coordinator.completed_candles == 1


def test_multiple_symbols_use_separate_builders():
    coordinator, _ = make_coordinator()

    coordinator.process_event(
        make_tick(symbol="EURUSD")
    )

    coordinator.process_event(
        make_tick(
            symbol="GBPUSD",
            price=1.2500,
        )
    )

    assert len(coordinator.builders) == 2
    assert coordinator.get_builder("EURUSD") is not None
    assert coordinator.get_builder("GBPUSD") is not None


def test_market_mismatch_rejected():
    coordinator, _ = make_coordinator()

    with pytest.raises(
        StreamCoordinatorError,
        match="market",
    ):
        coordinator.process_event(
            make_tick(market="OTC")
        )

    assert coordinator.rejected_ticks == 1


def test_invalid_symbol_rejected():
    coordinator, _ = make_coordinator()

    with pytest.raises(StreamCoordinatorError):
        coordinator.process_event({
            "event": "tick",
            "symbol": "",
            "market": "NORMAL",
            "price": 1.085,
            "time": 1700000000,
        })

    assert coordinator.rejected_ticks == 1


def test_invalid_event_rejected():
    coordinator, _ = make_coordinator()

    with pytest.raises(StreamCoordinatorError):
        coordinator.process_event(None)


def test_invalid_tick_is_counted_as_rejected():
    coordinator, _ = make_coordinator()

    coordinator.process_event(make_tick())

    result = coordinator.process_event(
        make_tick(
            price=-1,
            timestamp=1700000010,
        )
    )

    assert result is None
    assert coordinator.rejected_ticks == 1


def test_normal_and_otc_coordinators_are_separate():
    normal, _ = make_coordinator(market="NORMAL")
    otc, _ = make_coordinator(market="OTC")

    normal.process_event(
        make_tick(market="NORMAL")
    )

    otc.process_event(
        make_tick(market="OTC")
    )

    assert normal.market == "NORMAL"
    assert otc.market == "OTC"

    assert normal.get_builder("EURUSD").market == "NORMAL"
    assert otc.get_builder("EURUSD").market == "OTC"


# =========================================================
# BUILDERS AND STATUS
# =========================================================


def test_get_builder_normalizes_symbol():
    coordinator, _ = make_coordinator()

    coordinator.process_event(make_tick())

    assert coordinator.get_builder("eurusd") is not None


def test_unknown_builder_returns_none():
    coordinator, _ = make_coordinator()

    assert coordinator.get_builder("EURUSD") is None


def test_get_all_completed_candles():
    coordinator, _ = make_coordinator()

    for timestamp in [
        1700000000,
        1700000060,
        1700000120,
    ]:
        coordinator.process_event(
            make_tick(timestamp=timestamp)
        )

    result = coordinator.get_all_completed_candles()

    assert "EURUSD" in result
    assert len(result["EURUSD"]) == 2


def test_status_reports_activity():
    coordinator, _ = make_coordinator()

    coordinator.process_event(make_tick())

    status = coordinator.get_status()

    assert status["market"] == "NORMAL"
    assert status["received_events"] == 1
    assert status["received_ticks"] == 1
    assert status["symbols"] == ["EURUSD"]


def test_reset_clears_state():
    coordinator, _ = make_coordinator()

    coordinator.process_event(make_tick())

    coordinator.reset()

    assert coordinator.builders == {}
    assert coordinator.received_events == 0
    assert coordinator.received_ticks == 0
    assert coordinator.completed_candles == 0
    assert coordinator.rejected_ticks == 0
    assert coordinator.ignored_events == 0


def test_reset_while_running_is_rejected():
    coordinator, _ = make_coordinator()

    coordinator.running = True

    with pytest.raises(
        StreamCoordinatorError,
        match="Stop the coordinator",
    ):
        coordinator.reset()


# =========================================================
# NORMAL STREAM OPERATION
# =========================================================


def test_run_yields_completed_candles():
    async def scenario():
        events = [
            make_tick(timestamp=1700000000),
            make_tick(timestamp=1700000060),
            make_tick(timestamp=1700000120),
        ]

        coordinator, stream = make_coordinator(events)

        results = []

        async for candle in coordinator.run(
            symbols=["EURUSD"]
        ):
            results.append(candle)

        assert len(results) == 2
        assert results[0]["complete"] is True
        assert results[1]["complete"] is True

        assert stream.received_symbols == ["EURUSD"]
        assert stream.received_market == "NORMAL"
        assert coordinator.running is False

    run_async(scenario())


def test_run_removes_duplicate_symbols():
    async def scenario():
        coordinator, stream = make_coordinator([])

        async for _ in coordinator.run(
            symbols=["eurusd", "EURUSD", "gbpusd"]
        ):
            pass

        assert stream.received_symbols == [
            "EURUSD",
            "GBPUSD",
        ]

    run_async(scenario())


@pytest.mark.parametrize(
    "symbols",
    [
        [],
        None,
        ["EURUSD", ""],
        ["EURUSD", 123],
    ],
)
def test_run_rejects_invalid_symbols(symbols):
    async def scenario():
        coordinator, _ = make_coordinator()

        with pytest.raises(ValueError):
            async for _ in coordinator.run(symbols=symbols):
                pass

    run_async(scenario())


def test_run_rejects_second_concurrent_start():
    async def scenario():
        coordinator, _ = make_coordinator()

        coordinator.running = True

        with pytest.raises(
            StreamCoordinatorError,
            match="already running",
        ):
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        coordinator.running = False

    run_async(scenario())


def test_run_passes_custom_provider_parameters():
    async def scenario():
        coordinator, stream = make_coordinator([])

        async for _ in coordinator.run(
            symbols=["EURUSD"],
            params={
                "instrument": "EURUSD",
                "feed": "demo",
            },
        ):
            pass

        assert stream.received_params == {
            "instrument": "EURUSD",
            "feed": "demo",
        }

    run_async(scenario())


def test_run_propagates_live_stream_error():
    async def scenario():
        coordinator, _ = make_coordinator([])

        coordinator.stream.error = LiveStreamError(
            "Connection failed"
        )

        with pytest.raises(LiveStreamError):
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        assert coordinator.running is False

    run_async(scenario())


def test_run_wraps_unexpected_errors():
    async def scenario():
        coordinator, _ = make_coordinator([])

        coordinator.stream.error = RuntimeError(
            "Unexpected failure"
        )

        with pytest.raises(StreamCoordinatorError):
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        assert coordinator.running is False

    run_async(scenario())


def test_run_cannot_leave_coordinator_running():
    async def scenario():
        coordinator, _ = make_coordinator([])

        async for _ in coordinator.run(
            symbols=["EURUSD"]
        ):
            pass

        assert coordinator.running is False

    run_async(scenario())


# =========================================================
# RECOVERY CONFIGURATION
# =========================================================


def test_recovery_configuration_validation():
    invalid_configurations = [
        {"max_reconnect_attempts": -1},
        {"max_reconnect_attempts": 1.5},
        {"max_reconnect_attempts": True},
        {"retry_initial_delay": -1},
        {"retry_initial_delay": float("inf")},
        {"retry_max_delay": -1},
        {"retry_max_delay": float("nan")},
    ]

    for configuration in invalid_configurations:
        with pytest.raises(ValueError):
            StreamCoordinator(
                stream=MockStream(),
                **configuration,
            )


# =========================================================
# RECONNECTION
# =========================================================


def test_reconnects_after_live_stream_error():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {
                    "events": [
                        make_tick(timestamp=1700000000)
                    ],
                    "error": LiveStreamError(
                        "Connection lost"
                    ),
                },
                {
                    "events": [
                        make_tick(timestamp=1700000060)
                    ],
                },
            ]
        )

        results = []

        async for candle in coordinator.run(
            symbols=["EURUSD"]
        ):
            results.append(candle)

        assert stream.connection_count == 2
        assert len(results) == 1
        assert coordinator.received_ticks == 2
        assert coordinator.completed_candles == 1
        assert coordinator.running is False

    run_async(scenario())


def test_reconnect_preserves_partial_candle_builder():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {
                    "events": [
                        make_tick(
                            timestamp=1700000000,
                            price=1.085,
                        )
                    ],
                    "error": LiveStreamError(
                        "Connection interrupted"
                    ),
                },
                {
                    "events": [
                        make_tick(
                            timestamp=1700000060,
                            price=1.090,
                        )
                    ],
                },
            ]
        )

        results = []

        async for candle in coordinator.run(
            symbols=["EURUSD"]
        ):
            results.append(candle)

        builder = coordinator.get_builder("EURUSD")

        assert stream.connection_count == 2
        assert builder is not None
        assert len(results) == 1
        assert results[0]["open"] == 1.085
        assert results[0]["close"] == 1.085
        assert coordinator.received_ticks == 2

    run_async(scenario())


def test_retry_limit_is_enforced():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {"error": LiveStreamError("Failure 1")},
                {"error": LiveStreamError("Failure 2")},
                {"error": LiveStreamError("Failure 3")},
            ]
        )

        with pytest.raises(LiveStreamError):
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        assert stream.connection_count == 3
        assert coordinator.running is False

    run_async(scenario())


def test_no_reconnection_when_retry_limit_is_zero():
    async def scenario():
        coordinator, stream = make_coordinator(
            [],
            max_reconnect_attempts=0,
        )

        stream.error = LiveStreamError(
            "Connection failed"
        )

        with pytest.raises(LiveStreamError):
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        assert stream.connection_count == 1

    run_async(scenario())


# =========================================================
# CLEAN STREAM TERMINATION
# =========================================================


def test_normal_stream_termination_can_trigger_reconnection():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {
                    "events": [
                        make_tick(timestamp=1700000000)
                    ],
                },
                {
                    "events": [
                        make_tick(timestamp=1700000060)
                    ],
                },
            ],
            max_reconnect_attempts=1,
            reconnect_on_clean_close=True,
        )

        results = []

        async for candle in coordinator.run(
            symbols=["EURUSD"]
        ):
            results.append(candle)

        assert stream.connection_count == 2
        assert len(results) == 1
        assert coordinator.completed_candles == 1

    run_async(scenario())


def test_normal_stream_termination_does_not_retry_by_default():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {
                    "events": [
                        make_tick(timestamp=1700000000)
                    ],
                },
                {
                    "events": [
                        make_tick(timestamp=1700000060)
                    ],
                },
            ],
        )

        results = []

        async for candle in coordinator.run(
            symbols=["EURUSD"]
        ):
            results.append(candle)

        assert stream.connection_count == 1
        assert results == []

    run_async(scenario())


def test_reconnection_stops_after_clean_close_retry_limit():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {"events": []},
                {"events": []},
                {"events": []},
            ],
            reconnect_on_clean_close=True,
        )

        async for _ in coordinator.run(
            symbols=["EURUSD"]
        ):
            pass

        assert stream.connection_count == 3
        assert coordinator.running is False

    run_async(scenario())


# =========================================================
# RETRY BACKOFF
# =========================================================


def test_retry_delay_uses_exponential_backoff(monkeypatch):
    async def scenario():
        delays = []

        async def fake_sleep(delay):
            delays.append(delay)

        monkeypatch.setattr(
            "data.stream_coordinator.asyncio.sleep",
            fake_sleep,
        )

        coordinator, stream = make_recovery_coordinator(
            [
                {"error": LiveStreamError("Failure 1")},
                {"error": LiveStreamError("Failure 2")},
                {"events": []},
            ],
            retry_initial_delay=1,
            retry_max_delay=10,
        )

        async for _ in coordinator.run(
            symbols=["EURUSD"]
        ):
            pass

        assert stream.connection_count == 3
        assert delays == [1, 2]

    run_async(scenario())


def test_retry_delay_respects_maximum_backoff(monkeypatch):
    async def scenario():
        delays = []

        async def fake_sleep(delay):
            delays.append(delay)

        monkeypatch.setattr(
            "data.stream_coordinator.asyncio.sleep",
            fake_sleep,
        )

        coordinator, stream = make_recovery_coordinator(
            [
                {"error": LiveStreamError("Failure 1")},
                {"error": LiveStreamError("Failure 2")},
                {"error": LiveStreamError("Failure 3")},
                {"events": []},
            ],
            max_reconnect_attempts=3,
            retry_initial_delay=2,
            retry_max_delay=3,
        )

        async for _ in coordinator.run(
            symbols=["EURUSD"]
        ):
            pass

        assert stream.connection_count == 4
        assert delays == [2, 3, 3]

    run_async(scenario())


# =========================================================
# RECOVERY STATUS COUNTERS
# =========================================================


def test_recovery_status_counters_are_updated():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {
                    "events": [],
                    "error": LiveStreamError("Connection lost"),
                },
                {
                    "events": [],
                },
            ]
        )

        async for _ in coordinator.run(
            symbols=["EURUSD"]
        ):
            pass

        status = coordinator.get_status()

        assert stream.connection_count == 2
        assert status["connection_attempts"] == 2
        assert status["reconnections"] == 1
        assert status["connection_failures"] == 1

    run_async(scenario())


def test_recovery_counters_start_at_zero():
    coordinator, _ = make_coordinator()

    status = coordinator.get_status()

    assert status["connection_attempts"] == 0
    assert status["reconnections"] == 0
    assert status["connection_failures"] == 0


def test_failed_reconnections_are_counted():
    async def scenario():
        coordinator, stream = make_recovery_coordinator(
            [
                {"error": LiveStreamError("Failure 1")},
                {"error": LiveStreamError("Failure 2")},
                {"error": LiveStreamError("Failure 3")},
            ]
        )

        with pytest.raises(LiveStreamError):
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        status = coordinator.get_status()

        assert stream.connection_count == 3
        assert status["connection_attempts"] == 3
        assert status["reconnections"] == 2
        assert status["connection_failures"] == 3

    run_async(scenario())


# =========================================================
# CANCELLATION
# =========================================================


def test_cancellation_does_not_trigger_reconnection():
    async def scenario():
        stream = BlockingMockStream()

        coordinator = StreamCoordinator(
            stream=stream,
            market="NORMAL",
            timeframe="1m",
            max_reconnect_attempts=2,
            retry_initial_delay=0,
            retry_max_delay=0,
        )

        async def consume():
            async for _ in coordinator.run(
                symbols=["EURUSD"]
            ):
                pass

        task = asyncio.create_task(consume())

        await stream.started.wait()

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert stream.connection_count == 1
        assert coordinator.running is False

    run_async(scenario())
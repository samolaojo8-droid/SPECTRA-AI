"""Partial-candle handling, reconnection and stream health (offline fakes)."""
import asyncio
import inspect

import pytest
from pocket_option.models import UpdateCloseValueItem

import main
from data import candle_builder, live_stream, stream_coordinator
from data.live_stream import (
    LiveMarketStream,
    LiveStreamConfigError,
    LiveStreamError,
)
from data.persistent_stream import PersistentStream
from data.stream_coordinator import StreamCoordinator, StreamCoordinatorError
from database import candle_repository
from database.candle_repository import CandleRepository, RepositoryError
from services.market_data_service import MarketDataService


START = 1700000040  # aligned to 1m
MARKETS = ["NORMAL", "OTC"]


def at(minute, second=10, price=1.1):
    return (START + minute * 60 + second, price)


def minutes(*values):
    return [at(value) for value in values]


class Connection:
    """One provider connection: ticks, then silence or a disconnect."""

    def __init__(self, ticks=(), disconnect=False, fail=False):
        self.ticks = list(ticks)
        self.disconnect_after = disconnect
        self.fail = fail
        self.handlers = {}
        self.on = self
        self.emit = Emit(self)
        self.asset = None
        self.shut_down = False

    def __getattr__(self, name):
        return lambda callback: self.handlers.__setitem__(name, callback)

    async def connect(self, region):
        if self.fail:
            raise ConnectionError("unreachable")
        await self.handlers["connect"]()

    async def disconnect(self):
        raise AssertionError("shutdown() must be used so the SDK stays stopped")

    async def shutdown(self):
        self.shut_down = True


# `on.connect(cb)` and `connect(region)` share a name, so registration is separate.
class Registrar:
    def __init__(self, handlers):
        self.handlers = handlers

    def __getattr__(self, name):
        return lambda callback: self.handlers.__setitem__(name, callback)


class Emit:
    def __init__(self, connection):
        self.connection = connection

    async def auth(self, _):
        connection = self.connection
        await connection.handlers["success_auth"]({})
        for tick in connection.ticks:
            item = tick if isinstance(tick, dict) else {
                "asset": connection.asset, "timestamp": tick[0], "value": tick[1],
            }
            item.setdefault("asset", connection.asset)
            await connection.handlers["update_close_value"]([item])
        if connection.disconnect_after:
            await connection.handlers["disconnect"]()

    async def subscribe_to_asset(self, asset):
        pass


class Provider:
    def __init__(self, *connections, market="NORMAL"):
        self.pending = list(connections)
        self.used = []
        self.asset = "EURUSD_otc" if market == "OTC" else "EURUSD"

    def __call__(self):
        connection = self.pending.pop(0) if self.pending else Connection()
        connection.asset = self.asset
        connection.on = Registrar(connection.handlers)
        self.used.append(connection)
        return connection


@pytest.fixture(autouse=True)
def demo_environment(monkeypatch):
    monkeypatch.setenv("PO_SESSION", "demo-session")
    monkeypatch.setenv("PO_UID", "123456")
    monkeypatch.setenv("PO_IS_DEMO", "1")


@pytest.fixture
def repository():
    repo = CandleRepository("sqlite:///:memory:")
    yield repo
    repo.close()


def build(provider, repository, market="NORMAL", idle_timeout=5, **options):
    live = LiveMarketStream(
        timeout=1, idle_timeout=idle_timeout, client_factory=provider
    )
    options.setdefault("max_reconnect_attempts", None)
    options.setdefault("retry_initial_delay", 0)
    coordinator = StreamCoordinator(live, market=market, **options)
    return PersistentStream(coordinator, repository, symbols=["EURUSD"])


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


async def consume(stream, condition):
    """Run a stream in the background until condition holds, then cancel it."""

    async def drain():
        async for _ in stream.run():
            pass

    task = asyncio.create_task(drain())
    try:
        await until(condition)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


def stored_minutes(repository, market="NORMAL"):
    return [
        (candle["time"] - START) // 60
        for candle in repository.get_candles("EURUSD", market)
    ]


# --- partial candles ----------------------------------------------------


@pytest.mark.parametrize("market", MARKETS)
@pytest.mark.parametrize("second", [0, 0.001, 1, 30, 59.999])
def test_startup_interval_is_never_stored(repository, market, second):
    ticks = [
        at(0, second, 9.0),
        at(1, 0, 1.1), at(1, 30, 1.3), at(1, 59, 1.2),
        at(2, 0),
    ]
    stream = build(
        Provider(Connection(ticks), market=market), repository, market
    )

    asyncio.run(consume(stream, lambda: stream.candles_saved == 1))

    assert stored_minutes(repository, market) == [1]
    [candle] = repository.get_candles("EURUSD", market)
    assert (candle["open"], candle["high"], candle["close"]) == (1.1, 1.3, 1.2)
    assert candle["volume"] == 3
    assert stream.coordinator.stream.partial_candles_discarded == 1


@pytest.mark.parametrize("market", MARKETS)
def test_nothing_is_stored_until_a_full_interval_closes(repository, market):
    provider = Provider(Connection([at(0, 45), at(1, 0)]), market=market)
    stream = build(provider, repository, market)
    live = stream.coordinator.stream

    asyncio.run(consume(stream, lambda: live.partial_candles_discarded == 1))

    assert repository.count_candles() == 0


@pytest.mark.parametrize("market", MARKETS)
def test_intervals_on_both_sides_of_a_gap_are_discarded(repository, market):
    provider = Provider(Connection(minutes(0, 1, 2, 5, 6, 7)), market=market)
    stream = build(provider, repository, market)

    asyncio.run(consume(stream, lambda: stream.candles_saved == 2))

    assert stored_minutes(repository, market) == [1, 6]


# --- individual bad data ------------------------------------------------


@pytest.mark.parametrize("market", MARKETS)
@pytest.mark.parametrize("bad", [
    {"timestamp": START + 70, "value": float("nan")},
    {"timestamp": START + 70, "value": -1},
    {"timestamp": float("inf"), "value": 1.1},
    {"timestamp": START + 70, "value": None},
    {"asset": None, "timestamp": START + 70, "value": 1.1},
    {"timestamp": START + 5, "value": 1.1},  # out of order
])
def test_one_bad_tick_keeps_the_same_connection(repository, market, bad):
    provider = Provider(
        Connection([at(0), at(1), dict(bad), at(2)]), market=market
    )
    stream = build(provider, repository, market)

    asyncio.run(consume(stream, lambda: stream.candles_saved == 1))

    assert stored_minutes(repository, market) == [1]
    assert stream.coordinator.stream.rejected_ticks == 1
    assert stream.coordinator.connection_failures == 0
    assert len(provider.used) == 1


# --- reconnection -------------------------------------------------------


@pytest.mark.parametrize("market", MARKETS)
def test_reconnect_discards_partials_and_never_duplicates(repository, market):
    provider = Provider(
        Connection(minutes(0, 1, 2), disconnect=True),
        # Replays minute 1, which is already stored.
        Connection(minutes(0, 1, 2), disconnect=True),
        Connection(minutes(3, 4, 5)),
        market=market,
    )
    stream = build(provider, repository, market)

    asyncio.run(consume(stream, lambda: stream.candles_saved == 2))

    assert stored_minutes(repository, market) == [1, 4]
    assert stream.duplicates == 1
    assert stream.coordinator.reconnections == 2
    assert all(connection.shut_down for connection in provider.used)


@pytest.mark.parametrize("market", MARKETS)
def test_connection_failures_back_off_exponentially_to_a_cap(repository, market):
    provider = Provider(
        *[Connection(fail=True) for _ in range(6)],
        Connection(minutes(0, 1, 2), disconnect=True),
        Connection(fail=True),
        Connection(minutes(3, 4, 5)),
        market=market,
    )
    stream = build(
        provider, repository, market,
        retry_initial_delay=1, retry_max_delay=8,
    )
    coordinator = stream.coordinator
    delays = []

    async def record(retry_number):
        delays.append(coordinator._get_retry_delay(retry_number))

    coordinator._wait_before_reconnect = record

    asyncio.run(consume(stream, lambda: stream.candles_saved == 2))

    # A delivered candle resets the backoff.
    assert delays == [1, 2, 4, 8, 8, 8, 1, 2]


def test_unlimited_retries_do_not_overflow():
    coordinator = StreamCoordinator(max_reconnect_attempts=None)
    assert coordinator._get_retry_delay(100000) == coordinator.retry_max_delay


@pytest.mark.parametrize("market", MARKETS)
def test_silent_connection_is_replaced(repository, market):
    provider = Provider(
        Connection(), Connection(minutes(0, 1, 2)), market=market
    )
    stream = build(provider, repository, market, idle_timeout=0.05)

    asyncio.run(consume(stream, lambda: stream.candles_saved == 1))

    assert provider.used[0].shut_down
    assert "No valid price update" in stream.coordinator.last_error


def test_configuration_errors_are_not_retried(monkeypatch, repository):
    monkeypatch.setenv("PO_IS_DEMO", "0")
    stream = build(Provider(), repository)

    async def scenario():
        with pytest.raises(Exception) as caught:
            async for _ in stream.run():
                pass
        assert isinstance(caught.value.__cause__, LiveStreamConfigError)

    asyncio.run(scenario())

    assert stream.coordinator.connection_attempts == 1
    assert stream.get_status()["health"] == "failed"


def test_bounded_attempts_end_in_a_failed_state(repository):
    provider = Provider(*[Connection(fail=True) for _ in range(3)])
    coordinator = build(
        provider, repository, max_reconnect_attempts=2
    ).coordinator

    async def scenario():
        with pytest.raises(LiveStreamError):
            async for _ in coordinator.run(["EURUSD"]):
                pass

    asyncio.run(scenario())

    assert coordinator.health() == "failed"
    assert "ConnectionError" in coordinator.last_error


def test_sdk_reconnection_is_disabled(monkeypatch):
    created = []
    connection = Connection(minutes(0, 1, 2))
    connection.asset = "EURUSD"
    connection.on = Registrar(connection.handlers)

    def factory(**options):
        created.append(options)
        return connection

    monkeypatch.setattr("pocket_option.PocketOptionClient", factory)

    async def scenario():
        events = LiveMarketStream(timeout=1).connect(["EURUSD"])
        await anext(events)
        await events.aclose()

    asyncio.run(scenario())

    assert created == [{"reconnection": False}]
    assert connection.shut_down


# --- health, shutdown and restart ---------------------------------------


def service_for(*streams, **options):
    options.setdefault("restart_failed_streams", True)
    options.setdefault("restart_initial_delay", 0)
    return MarketDataService(persistent_streams=list(streams), **options)


def health(service):
    return [item["health"] for item in service.get_status()["streams"]]


def test_health_follows_both_streams_and_shutdown_is_clean(repository):
    providers = [
        Provider(Connection(minutes(0, 1, 2)), market=market)
        for market in MARKETS
    ]
    service = service_for(*[
        build(provider, repository, market)
        for provider, market in zip(providers, MARKETS)
    ])

    async def scenario():
        await service.start()
        await until(lambda: service.get_status()["healthy"])
        assert health(service) == ["healthy", "healthy"]
        await asyncio.wait_for(service.stop(), timeout=2)

    asyncio.run(scenario())

    status = service.get_status()
    assert status["healthy"] is False
    assert health(service) == ["stopped", "stopped"]
    assert status["stream_restarts"] == 0
    assert all(p.used[0].shut_down and len(p.used) == 1 for p in providers)


@pytest.mark.parametrize("market", MARKETS)
def test_reconnecting_stream_is_unhealthy_and_cancels_promptly(repository, market):
    provider = Provider(Connection(fail=True), market=market)
    service = service_for(
        build(provider, repository, market, retry_initial_delay=30)
    )

    async def scenario():
        await service.start()
        await until(lambda: health(service) == ["reconnecting"])
        status = service.get_status()
        assert status["healthy"] is False
        assert "ConnectionError" in status["streams"][0]["last_error"]
        line = main.describe_stream_health(service, market)
        assert line.startswith("Live stream: RECONNECTING\nLast error:")
        await asyncio.wait_for(service.stop(), timeout=2)

    asyncio.run(scenario())

    assert len(provider.used) == 1
    assert health(service) == ["stopped"]


@pytest.mark.parametrize("market", MARKETS)
def test_database_failure_restarts_the_stream(repository, market):
    provider = Provider(
        Connection(minutes(0, 1, 2)),
        Connection(minutes(2, 3, 4)),
        market=market,
    )
    stream = build(provider, repository, market)
    save = repository.save_candle
    outage = [RepositoryError("database down")]

    def flaky(candle, *args):
        if outage:
            raise outage.pop()
        return save(candle, *args)

    repository.save_candle = flaky
    service = service_for(stream)

    async def scenario():
        await service.start()
        await until(lambda: stream.candles_saved == 1)
        assert service.get_status()["stream_restarts"] == 1
        assert health(service) == ["healthy"]
        [status] = service.get_status()["streams"]
        assert status["last_error"] == "Candle persistence failed."
        await service.stop()

    asyncio.run(scenario())

    assert stored_minutes(repository, market) == [3]
    assert provider.used[0].shut_down


def test_failed_and_stopped_streams_are_reported(monkeypatch, repository):
    monkeypatch.setenv("PO_IS_DEMO", "0")
    broken = build(Provider(), repository)
    service = service_for(broken)

    async def scenario():
        await service.start()
        await service.wait()

    asyncio.run(scenario())

    assert health(service) == ["failed"]
    assert service.get_status()["healthy"] is False
    assert "FAILED" in main.describe_stream_health(service, "NORMAL")
    assert main.describe_stream_health(None, "OTC") == "Live stream: NOT RUNNING"


# --- documented completion semantics ------------------------------------


def test_provider_ticks_carry_no_candle_close_information():
    assert set(UpdateCloseValueItem.model_fields) == {
        "asset", "timestamp", "value",
    }


@pytest.mark.parametrize("module", [
    live_stream, stream_coordinator, candle_builder, candle_repository,
])
def test_docs_do_not_claim_provider_confirmation(module):
    source = " ".join(inspect.getsource(module).lower().split())
    assert "provider-confirmed" not in source
    assert "closed-candle subscriptions" not in source
    assert "candle-close event" in source or "data.live_stream" in source


@pytest.mark.parametrize("statement", [
    "Pocket Option supplies live ticks",
    "does not send candle-close events",
    "SPECTRA builds candles from the ticks it observes",
    "inferred conservatively from adjacent time intervals",
    "partial first interval",
    "both sides of a detected gap",
    "cannot be guaranteed to be detected",
])
def test_live_stream_documents_completion_rules(statement):
    assert statement in " ".join(live_stream.__doc__.split())


@pytest.mark.parametrize("market", MARKETS)
def test_silence_within_an_interval_is_not_detected(repository, market):
    """The documented limit: one tick per interval satisfies the inference."""
    ticks = [at(0, 59), at(1, 1, 1.2), at(2, 59)]
    stream = build(
        Provider(Connection(ticks), market=market), repository, market
    )

    asyncio.run(consume(stream, lambda: stream.candles_saved == 1))

    [candle] = repository.get_candles("EURUSD", market)
    assert candle["volume"] == 1


def test_incomplete_candle_is_refused_without_claiming_confirmation():
    event = {"event": "candle", "symbol": "EURUSD", "market": "NORMAL",
             "timeframe": "1m", "complete": False}
    with pytest.raises(StreamCoordinatorError, match="marked complete"):
        StreamCoordinator().process_event(event)

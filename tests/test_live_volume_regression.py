"""Regression: live candles failed with 'Volume must be a non-negative integer.'

The Pocket Option tick payload has no volume. CandleBuilder counts ticks as an
int, and StreamCoordinator used to turn that count into a float.
"""
import asyncio

import pytest
from pocket_option.models import UpdateCloseValueItem

from data.live_stream import LiveMarketStream
from data.market_data import MarketDataClient, MarketDataError
from data.persistent_stream import PersistentStream, PersistentStreamError
from data.stream_coordinator import StreamCoordinator
from database.candle_repository import (
    CandleRepository,
    InvalidCandleError,
    RepositoryError,
)


START = 1700000040  # aligned to 1m
MARKETS = ["NORMAL", "OTC"]


def candle(market="NORMAL", offset=0, **changes):
    value = {
        "event": "candle", "symbol": "EURUSD", "market": market,
        "timeframe": "1m", "time": START + offset * 60,
        "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15,
        "volume": 2, "complete": True,
    }
    value.update(changes)
    return value


class EventStream:
    def __init__(self, events):
        self.events = events

    async def connect(self, **_):
        for event in self.events:
            yield event


class Registrar:
    def __init__(self):
        self.handlers = {}

    def __getattr__(self, name):
        return lambda callback: self.handlers.__setitem__(name, callback)


class SdkClient:
    """Delivers the SDK's real tick model, as the provider connection does."""

    def __init__(self, asset):
        self.asset = asset
        self.on = Registrar()
        self.handlers = self.on.handlers
        self.emit = self

    async def connect(self, region):
        await self.handlers["connect"]()

    async def auth(self, _):
        await self.handlers["success_auth"]({})
        for offset in (-30, 1, 20, 61):
            await self.handlers["update_close_value"]([
                UpdateCloseValueItem.model_validate({
                    "asset": self.asset,
                    "timestamp": START + offset + 0.5,
                    "value": "1.17",
                })
            ])

    async def subscribe_to_asset(self, asset):
        pass

    async def disconnect(self):
        pass


def collect(stream, count):
    async def scenario():
        output = []
        generator = stream.run()
        async for item in generator:
            output.append(item)
            if len(output) == count:
                break
        await generator.aclose()
        return output

    return asyncio.run(scenario())


def persistent(events, repository, market="NORMAL"):
    coordinator = StreamCoordinator(EventStream(events), market=market)
    return PersistentStream(coordinator, repository, symbols=["EURUSD"])


@pytest.fixture
def repository():
    repo = CandleRepository("sqlite:///:memory:")
    yield repo
    repo.close()


@pytest.mark.parametrize("market", MARKETS)
def test_provider_ticks_are_stored_with_an_integer_tick_count(
    monkeypatch, repository, market
):
    monkeypatch.setenv("PO_UID", "123456")
    monkeypatch.setenv("PO_IS_DEMO", "1")
    asset = "EURUSD_otc" if market == "OTC" else "EURUSD"
    live = LiveMarketStream(
        ssid="demo", timeout=1, client_factory=lambda: SdkClient(asset)
    )
    stream = PersistentStream(
        StreamCoordinator(live, market=market), repository, symbols=["EURUSD"]
    )

    collect(stream, 1)

    [stored] = repository.get_candles("EURUSD", market)
    assert type(stored["volume"]) is int
    assert stored["volume"] == 2
    assert stream.candles_saved == 1


@pytest.mark.parametrize("raw, expected", [(0, 0), (2, 2), (2.0, 2), ("3", 3)])
def test_whole_volume_is_normalized_to_int(raw, expected):
    result = MarketDataClient._validate_candle(candle(volume=raw))
    assert type(result["volume"]) is int
    assert result["volume"] == expected


@pytest.mark.parametrize("raw", [
    -1, -1.0, 1.5, float("nan"), float("inf"), float("-inf"), None, "", "x", True,
])
def test_invalid_volume_is_still_rejected(repository, raw):
    with pytest.raises(MarketDataError):
        MarketDataClient._validate_candle(candle(volume=raw))
    with pytest.raises(InvalidCandleError):
        repository.save_candle(candle(volume=raw))
    assert repository.count_candles() == 0


@pytest.mark.parametrize("market", MARKETS)
@pytest.mark.parametrize("bad", [
    {"volume": float("nan")}, {"volume": -1}, {"high": 0.5}, {"time": START + 1},
])
def test_malformed_provider_candle_is_skipped(repository, market, bad):
    events = [candle(market, **bad), candle(market, offset=1)]
    stream = persistent(events, repository, market)

    output = collect(stream, 2)

    assert [item["time"] for item in output] == [START + 60]
    assert stream.coordinator.rejected_candles == 1
    assert repository.count_candles(market=market) == 1


class ScriptedRepository:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    def save_candle(self, _):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_candle_rejected_by_repository_does_not_stop_stream():
    stream = persistent(
        [candle(), candle(offset=1)],
        ScriptedRepository(InvalidCandleError("bad"), {"status": "SUCCESS"}),
    )

    assert len(collect(stream, 2)) == 1
    assert stream.get_status()["candles_rejected"] == 1
    assert stream.candles_saved == 1


def test_database_failure_still_stops_stream():
    stream = persistent(
        [candle()], ScriptedRepository(RepositoryError("database down"))
    )

    with pytest.raises(PersistentStreamError):
        collect(stream, 1)
    assert stream.persistence_errors == 1

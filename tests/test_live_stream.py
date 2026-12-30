import asyncio

import pytest

from data.live_stream import LiveMarketStream, LiveStreamError


def row(timestamp=1700000000, closed=True):
    return {
        "time": timestamp,
        "open": 1.100,
        "high": 1.102,
        "low": 1.099,
        "close": 1.101,
        "volume": 10,
        "is_closed": closed,
    }


class FakeClient:
    def __init__(self, demo=True, connected=True, valid=True):
        self.demo = demo
        self.connected = connected
        self.valid = valid
        self.assets = []
        self.unsubscribed = []
        self.shutdown_called = False

    async def wait_for_assets(self, timeout):
        self.timeout = timeout

    def is_connected(self):
        return self.connected

    def is_ssid_valid(self):
        return self.valid

    def is_demo(self):
        return self.demo

    async def subscribe_symbol(self, asset):
        self.assets.append(asset)
        async def updates():
            yield row()
        return updates()

    async def unsubscribe(self, asset):
        self.unsubscribed.append(asset)

    async def shutdown(self):
        self.shutdown_called = True


def run(coro):
    return asyncio.run(coro)


def test_stream_initialization_and_normalization():
    stream = LiveMarketStream(ssid="demo-session", timeout=12)
    assert stream.timeout == 12
    assert stream._normalize_market(" otc ") == "OTC"
    assert stream._normalize_symbols(["eurusd", "EURUSD", "GBPUSD"]) == ["EURUSD", "GBPUSD"]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), True, "10"])
def test_invalid_timeout(timeout):
    with pytest.raises(ValueError):
        LiveMarketStream(timeout=timeout)


def test_missing_ssid_rejected():
    async def scenario():
        stream = LiveMarketStream(ssid="")
        with pytest.raises(LiveStreamError, match="PO_SSID"):
            async for _ in stream.connect(["EURUSD"]):
                pass
    run(scenario())


def test_invalid_market_and_symbols_rejected():
    with pytest.raises(ValueError):
        LiveMarketStream._normalize_market("invalid")
    with pytest.raises(ValueError):
        LiveMarketStream._normalize_symbols([])
    with pytest.raises(ValueError):
        LiveMarketStream._normalize_symbols(["EURUSD", ""])


def test_only_provider_confirmed_closed_candles_are_emitted():
    async def scenario():
        fake = FakeClient()
        stream = LiveMarketStream(
            ssid="demo-session",
            client_factory=lambda ssid: fake,
        )
        async for item in stream.connect(
            ["EURUSD"], market="OTC", params={"timeframe": "1m"}
        ):
            assert item["event"] == "candle"
            assert item["symbol"] == "EURUSD"
            assert item["market"] == "OTC"
            assert item["timeframe"] == "1m"
            assert item["complete"] is True
            assert item["close"] == 1.101
        assert fake.assets == ["EURUSD_otc"]
        assert fake.unsubscribed == ["EURUSD_otc"]
        assert fake.shutdown_called
    run(scenario())


@pytest.mark.parametrize("flags", [
    {"demo": False}, {"connected": False}, {"valid": False},
])
def test_refuses_invalid_or_non_demo_sessions(flags):
    async def scenario():
        fake = FakeClient(**flags)
        stream = LiveMarketStream(
            ssid="demo-session",
            client_factory=lambda ssid: fake,
        )
        with pytest.raises(LiveStreamError):
            async for _ in stream.connect(["EURUSD"]):
                pass
        assert fake.shutdown_called
    run(scenario())


def test_two_symbol_subscription_is_supported():
    async def scenario():
        fake = FakeClient()
        stream = LiveMarketStream(
            ssid="demo-session",
            client_factory=lambda ssid: fake,
        )
        output = []
        async for item in stream.connect(
            ["EURUSD", "GBPUSD"], market="NORMAL"
        ):
            output.append(item["symbol"])
        assert sorted(fake.assets) == ["EURUSD", "GBPUSD"]
        assert sorted(output) == ["EURUSD", "GBPUSD"]
    run(scenario())


def test_more_than_two_symbols_rejected_without_provider_connection():
    async def scenario():
        stream = LiveMarketStream(ssid="demo-session", client_factory=lambda _: FakeClient())
        with pytest.raises(LiveStreamError, match="two subscribed symbols"):
            async for _ in stream.connect(["EURUSD", "GBPUSD", "USDJPY"]):
                pass
    run(scenario())


def test_invalid_provider_candle_rejected():
    async def scenario():
        class BadClient(FakeClient):
            async def subscribe_symbol(self, asset):
                async def updates():
                    yield {"time": 1, "open": -1}
                return updates()
        stream = LiveMarketStream(
            ssid="demo-session",
            client_factory=lambda _: BadClient(),
        )
        with pytest.raises(LiveStreamError, match="invalid OHLCV"):
            async for _ in stream.connect(["EURUSD"]):
                pass
    run(scenario())


def test_no_synthetic_tick_fields_are_emitted():
    async def scenario():
        stream = LiveMarketStream(
            ssid="demo-session",
            client_factory=lambda _: FakeClient(),
        )
        async for item in stream.connect(["EURUSD"]):
            assert "price" not in item
            assert item["event"] == "candle"
    run(scenario())

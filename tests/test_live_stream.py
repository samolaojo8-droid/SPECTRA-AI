import asyncio

import pytest

from data.live_stream import LiveMarketStream, LiveStreamError


class EventGroup:
    def __init__(self):
        self.handlers = {}

    def __getattr__(self, name):
        def register(callback):
            self.handlers[name] = callback
            return callback
        return register


class FakeClient:
    def __init__(self, updates=None, disconnect_after_auth=False, disconnect_reason="server disconnect"):
        self.on = EventGroup()
        self.emit = self
        self.updates = updates or []
        self.disconnect_after_auth = disconnect_after_auth
        self.disconnect_reason = disconnect_reason
        self.subscribed = []
        self.disconnected = False

    async def connect(self, region):
        # The SDK supplies a Regions enum, not the literal string "DEMO".
        assert getattr(region, "name", None) == "DEMO"
        await self.on.handlers["connect"]()

    async def auth(self, authorization):
        assert authorization.is_demo == 1
        await self.on.handlers["success_auth"]({})
        if self.updates:
            await self.on.handlers["update_close_value"](self.updates)
        if self.disconnect_after_auth:
            await self.on.handlers["disconnect"](self.disconnect_reason)

    async def subscribe_to_asset(self, asset):
        self.subscribed.append(str(getattr(asset, "value", asset)))

    async def disconnect(self):
        self.disconnected = True


def run(coro):
    return asyncio.run(coro)


def configured_stream(monkeypatch, fake, **kwargs):
    monkeypatch.setenv("PO_SESSION", "demo-session")
    monkeypatch.setenv("PO_UID", "123456")
    monkeypatch.setenv("PO_IS_DEMO", "1")
    return LiveMarketStream(
        timeout=1,
        idle_timeout=1,
        client_factory=lambda: fake,
        **kwargs,
    )


def test_stream_initialization_and_normalization():
    stream = LiveMarketStream(ssid="demo-session", timeout=12)
    assert stream.timeout == 12
    assert stream._normalize_market(" otc ") == "OTC"
    assert stream._normalize_symbols(["eurusd", "EURUSD", "GBPUSD"]) == ["EURUSD", "GBPUSD"]


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), True, "10"])
def test_invalid_timeout(timeout):
    with pytest.raises(ValueError):
        LiveMarketStream(timeout=timeout)


def test_missing_session_rejected(monkeypatch):
    async def scenario():
        monkeypatch.setenv("PO_SESSION", "")
        monkeypatch.setenv("PO_UID", "123456")
        monkeypatch.setenv("PO_IS_DEMO", "1")
        stream = LiveMarketStream()
        with pytest.raises(LiveStreamError, match="PO_SESSION"):
            async for _ in stream.connect(["EURUSD"]):
                pass
    run(scenario())


@pytest.mark.parametrize("name,value", [
    ("PO_UID", ""), ("PO_UID", "not-numeric"), ("PO_IS_DEMO", "0"),
])
def test_invalid_or_non_demo_credentials_rejected(monkeypatch, name, value):
    async def scenario():
        monkeypatch.setenv("PO_SESSION", "demo-session")
        monkeypatch.setenv("PO_UID", "123456")
        monkeypatch.setenv("PO_IS_DEMO", "1")
        monkeypatch.setenv(name, value)
        stream = LiveMarketStream()
        with pytest.raises(LiveStreamError):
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


def test_tick_updates_are_built_into_completed_candles(monkeypatch):
    async def scenario():
        fake = FakeClient(updates=[
            {"asset": "EURUSD", "timestamp": 1699999950, "value": 1.0990},
            {"asset": "EURUSD", "timestamp": 1700000001, "value": 1.1000},
            {"asset": "EURUSD", "timestamp": 1700000020, "value": 1.1010},
            {"asset": "EURUSD", "timestamp": 1700000061, "value": 1.1020},
        ])
        stream = configured_stream(monkeypatch, fake)
        generator = stream.connect(["EURUSD"], market="NORMAL", params={"timeframe": "1m"})
        candle = await anext(generator)
        assert candle["event"] == "candle"
        assert candle["provider"] == "pocket-option"
        assert candle["symbol"] == "EURUSD"
        assert candle["market"] == "NORMAL"
        assert candle["timeframe"] == "1m"
        assert candle["complete"] is True
        assert candle["open"] == 1.1
        assert candle["high"] == 1.101
        assert candle["close"] == 1.101
        assert candle["volume"] == 2
        assert fake.subscribed == ["EURUSD"]
        await generator.aclose()
        assert fake.disconnected
    run(scenario())


def test_otc_asset_is_subscribed_and_mapped(monkeypatch):
    async def scenario():
        fake = FakeClient(updates=[
            {"asset": "EURUSD_otc", "timestamp": 1699999950, "value": 1.1},
            {"asset": "EURUSD_otc", "timestamp": 1700000001, "value": 1.2},
            {"asset": "EURUSD_otc", "timestamp": 1700000061, "value": 1.3},
        ])
        stream = configured_stream(monkeypatch, fake)
        generator = stream.connect(["EURUSD"], market="OTC")
        candle = await anext(generator)
        assert candle["market"] == "OTC"
        assert candle["symbol"] == "EURUSD"
        assert fake.subscribed == ["EURUSD_otc"]
        await generator.aclose()
    run(scenario())


def test_two_symbol_subscription_is_supported(monkeypatch):
    async def scenario():
        fake = FakeClient(updates=[
            {"asset": "EURUSD", "timestamp": 1699999950, "value": 1.1},
            {"asset": "EURUSD", "timestamp": 1700000001, "value": 1.1},
            {"asset": "EURUSD", "timestamp": 1700000061, "value": 1.2},
            {"asset": "GBPUSD", "timestamp": 1699999950, "value": 1.3},
            {"asset": "GBPUSD", "timestamp": 1700000001, "value": 1.3},
            {"asset": "GBPUSD", "timestamp": 1700000061, "value": 1.4},
        ])
        stream = configured_stream(monkeypatch, fake)
        generator = stream.connect(["EURUSD", "GBPUSD"], market="NORMAL")
        output = [await anext(generator), await anext(generator)]
        assert sorted(item["symbol"] for item in output) == ["EURUSD", "GBPUSD"]
        assert sorted(fake.subscribed) == ["EURUSD", "GBPUSD"]
        await generator.aclose()
        assert fake.disconnected
    run(scenario())

def test_more_than_two_symbols_rejected(monkeypatch):
    async def scenario():
        fake = FakeClient()
        stream = configured_stream(monkeypatch, fake)
        with pytest.raises(LiveStreamError, match="two subscribed symbols"):
            async for _ in stream.connect(["EURUSD", "GBPUSD", "USDJPY"]):
                pass
        assert not fake.subscribed
    run(scenario())


def test_invalid_tick_is_skipped_without_ending_the_connection(monkeypatch):
    async def scenario():
        fake = FakeClient(updates=[
            {"asset": "EURUSD", "timestamp": 1699999950, "value": 1.1},
            {"asset": "EURUSD", "timestamp": 1700000001, "value": float("nan")},
            {"asset": "EURUSD", "timestamp": 1700000002, "value": 1.2},
            {"asset": "EURUSD", "timestamp": 1700000061, "value": 1.3},
        ])
        stream = configured_stream(monkeypatch, fake)
        generator = stream.connect(["EURUSD"])
        candle = await anext(generator)
        assert candle["open"] == candle["high"] == 1.2
        assert candle["volume"] == 1
        assert stream.rejected_ticks == 1
        assert stream.last_status == "connected"
        await generator.aclose()
        assert fake.disconnected
    run(scenario())


def test_disconnect_reason_and_connection_age_are_recorded_safely(monkeypatch):
    async def scenario():
        fake = FakeClient(disconnect_after_auth=True, disconnect_reason="server disconnect")
        stream = configured_stream(monkeypatch, fake)
        with pytest.raises(LiveStreamError, match="stream disconnected"):
            async for _ in stream.connect(["EURUSD"], market="NORMAL"):
                pass
        assert stream.last_disconnect_reason == "server disconnect"
        assert isinstance(stream.last_connection_duration_seconds, float)
        assert stream.last_connection_duration_seconds >= 0
        assert fake.disconnected

    run(scenario())


def test_unknown_disconnect_reason_is_not_logged_or_exposed():
    assert LiveMarketStream._safe_disconnect_reason(("secret-session-data",)) == "unspecified"
    assert LiveMarketStream._safe_disconnect_reason(("ping timeout",)) == "ping timeout"

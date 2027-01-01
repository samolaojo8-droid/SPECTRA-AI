import asyncio
from types import SimpleNamespace

import pytest
from pocket_option.constants import Regions
from pocket_option.models import Asset

from data.market_data import MarketDataClient, MarketDataError


def candle(timestamp, close=1.101):
    return {
        "time": timestamp,
        "open": 1.100,
        "high": 1.102,
        "low": 1.099,
        "close": close,
        "volume": 100,
    }


class FakeEvent:
    def __init__(self):
        self.callback = None

    def __call__(self, callback):
        self.callback = callback


class FakeEvents:
    def __init__(self):
        self.connect = FakeEvent()
        self.success_auth = FakeEvent()
        self.load_history_period_fast = FakeEvent()


class FakeEmitter:
    def __init__(self):
        self.auth_payload = None
        self.history_request = None

    async def auth(self, payload):
        self.auth_payload = payload

    async def load_history_period(self, payload):
        self.history_request = payload


class FakeClient:
    def __init__(self, rows=None):
        self.on = FakeEvents()
        self.emit = FakeEmitter()
        self.rows = rows if rows is not None else [
            candle(1700000060), candle(1700000000)
        ]
        self.shutdown_called = False
        self.connected_region = None

    async def connect(self, region):
        self.connected_region = region
        await self.on.connect.callback()
        await self.on.success_auth.callback(None)

        request_asset = Asset.EURUSD_otc
        request_period = 60
        response = SimpleNamespace(
            asset=request_asset,
            period=request_period,
            data=[
                SimpleNamespace(**row) for row in self.rows
            ],
        )
        await self.on.load_history_period_fast.callback(response)

    async def shutdown(self):
        self.shutdown_called = True


def run(coro):
    return asyncio.run(coro)


def make_client(fake, **overrides):
    values = {
        "session": "demo-session-not-real",
        "uid": "123456",
        "is_demo": "1",
        "client_factory": lambda: fake,
    }
    values.update(overrides)
    return MarketDataClient(**values)


def test_timeframe_mapping_and_market_validation():
    assert MarketDataClient.TIMEFRAMES["1m"] == 60
    assert Asset("#AAPL_otc").value == "#AAPL_otc"
    assert Asset("SOL-USD_otc").value == "SOL-USD_otc"
    assert MarketDataClient.TIMEFRAMES["5m"] == 300
    assert MarketDataClient._validate_market(" otc ") == "OTC"
    with pytest.raises(MarketDataError):
        MarketDataClient._validate_market("bad")


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "10", 5001])
def test_invalid_limits_rejected(value):
    with pytest.raises(MarketDataError):
        MarketDataClient._validate_limit(value)


def test_provider_symbol_mapping():
    assert MarketDataClient._provider_symbol("EURUSD", "OTC") == "EURUSD_otc"
    assert MarketDataClient._provider_symbol("EURUSD_otc", "OTC") == "EURUSD_otc"
    assert MarketDataClient._provider_symbol("EURUSD", "NORMAL") == "EURUSD"
    assert MarketDataClient._provider_symbol("UKBrent", "NORMAL") == "UKBrent"
    assert MarketDataClient._provider_symbol("#AAPL_otc", "OTC") == "#AAPL_otc"
    assert MarketDataClient._provider_symbol("SOL-USD", "OTC") == "SOL-USD_otc"
    with pytest.raises(MarketDataError):
        MarketDataClient._provider_symbol("EURUSD_otc", "NORMAL")


@pytest.mark.parametrize("symbol", ["#AAPL", "#AAPL_otc", "SOL-USD", "SOL-USD_otc", "UKBrent"])
def test_valid_pocket_option_special_symbols_are_accepted(symbol):
    assert MarketDataClient._validate_symbol(symbol) == symbol


@pytest.mark.parametrize("symbol", ["", "EUR/USD", "AAPL!", "###", "A" * 41])
def test_invalid_symbols_are_rejected(symbol):
    with pytest.raises(MarketDataError):
        MarketDataClient._validate_symbol(symbol)


def test_candle_validation_and_gap_detection():
    normalized = MarketDataClient._validate_candle(candle(1700000000))
    assert normalized["close"] == 1.101
    assert MarketDataClient._detect_gaps(
        [{"time": 1700000000}, {"time": 1700000060}, {"time": 1700000180}], 60
    ) == {"runs": 1, "missingBars": 1}


@pytest.mark.parametrize("bad", [
    {"time": 0}, {"open": -1}, {"high": 1.0},
    {"low": 1.2}, {"volume": -1}, {"close": float("nan")},
])
def test_invalid_candle_rejected(bad):
    row = candle(1700000000)
    row.update(bad)
    with pytest.raises(MarketDataError):
        MarketDataClient._validate_candle(row)


def test_missing_demo_session_rejected():
    async def scenario():
        client = MarketDataClient(session="", uid="123", is_demo="1")
        with pytest.raises(MarketDataError, match="PO_SESSION"):
            await client.get_candles("EURUSD", market="NORMAL")
    run(scenario())


@pytest.mark.parametrize("settings", [
    {"uid": ""}, {"uid": "not-numeric"}, {"is_demo": "0"},
])
def test_invalid_uid_or_non_demo_mode_rejected(settings):
    async def scenario():
        client = MarketDataClient(
            session="demo-session-not-real",
            uid="123456",
            is_demo="1",
        )
        for key, value in settings.items():
            setattr(client, key, value)
        with pytest.raises(MarketDataError):
            await client.get_candles("EURUSD", market="NORMAL")
    run(scenario())


def test_historical_candles_use_pocket_option_demo_sdk():
    async def scenario():
        fake = FakeClient()
        client = make_client(fake)
        result = await client.get_candles(
            "EURUSD", market="OTC", timeframe="1m", limit=2, before=1700001000
        )
        assert fake.connected_region == Regions.DEMO
        assert fake.emit.auth_payload.is_demo == 1
        assert fake.emit.history_request.asset == Asset.EURUSD_otc
        assert fake.emit.history_request.period == 60
        assert fake.emit.history_request.offset == 120
        assert fake.emit.history_request.time == 1700001000
        assert fake.shutdown_called
        assert result["provider"] == "pocket-option"
        assert result["provider_symbol"] == "EURUSD_otc"
        assert result["market"] == "OTC"
        assert result["count"] == 2
        assert result["candles"][0]["time"] == 1700000000
        assert result["execution"] == "MANUAL_ONLY"
    run(scenario())


@pytest.mark.parametrize("settings", [
    {"session": "demo-session-not-real", "uid": "123", "is_demo": "0"},
    {"session": "demo-session-not-real", "uid": "", "is_demo": "1"},
])
def test_refuses_non_demo_or_invalid_credentials(settings):
    async def scenario():
        fake = FakeClient()
        client = make_client(fake, **settings)
        with pytest.raises(MarketDataError):
            await client.get_candles("EURUSD", market="NORMAL")
        assert not fake.shutdown_called
    run(scenario())


def test_duplicate_provider_candle_timestamps_rejected():
    async def scenario():
        duplicate_rows = [candle(1700000000), candle(1700000000)]
        fake = FakeClient(rows=duplicate_rows)
        client = make_client(fake)
        with pytest.raises(MarketDataError, match="Duplicate"):
            await client.get_candles("EURUSD", market="OTC")
        assert fake.shutdown_called
    run(scenario())


def test_provider_errors_are_sanitized():
    async def scenario():
        class Broken(FakeClient):
            async def connect(self, region):
                raise RuntimeError("provider failure with private session")

        fake = Broken()
        client = make_client(fake)
        with pytest.raises(MarketDataError, match="RuntimeError") as error:
            await client.get_candles("EURUSD", market="OTC")
        assert "demo-session-not-real" not in str(error.value)
        assert fake.shutdown_called
    run(scenario())

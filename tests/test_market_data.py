import asyncio

import pytest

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


class FakeClient:
    def __init__(self, rows=None, demo=True, connected=True, valid=True):
        self.rows = rows if rows is not None else [candle(1700000060), candle(1700000000)]
        self.demo = demo
        self.connected = connected
        self.valid = valid
        self.request = None
        self.shutdown_called = False

    async def wait_for_assets(self, timeout):
        self.timeout = timeout

    def is_connected(self):
        return self.connected

    def is_ssid_valid(self):
        return self.valid

    def is_demo(self):
        return self.demo

    async def candles(self, asset, period, count=100, end_time=None):
        self.request = (asset, period, count, end_time)
        return self.rows

    async def shutdown(self):
        self.shutdown_called = True


def run(coro):
    return asyncio.run(coro)


def test_timeframe_mapping_and_market_validation():
    assert MarketDataClient.TIMEFRAMES["1m"] == 60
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
    with pytest.raises(MarketDataError):
        MarketDataClient._provider_symbol("EURUSD_otc", "NORMAL")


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


def test_missing_ssid_rejected():
    async def scenario():
        client = MarketDataClient(ssid="")
        with pytest.raises(MarketDataError, match="PO_SSID"):
            await client.get_candles("EURUSD", market="NORMAL")
    run(scenario())


def test_historical_candles_use_demo_sdk_and_normalize_result():
    async def scenario():
        fake = FakeClient()
        client = MarketDataClient(
            ssid="demo-session-not-real",
            client_factory=lambda ssid: fake,
        )
        result = await client.get_candles(
            "EURUSD", market="OTC", timeframe="1m", limit=2, before=1700001000
        )
        assert fake.request == ("EURUSD_otc", 60, 2, 1700001000)
        assert fake.shutdown_called
        assert result["provider"] == "BinaryOptionsToolsV2"
        assert result["provider_symbol"] == "EURUSD_otc"
        assert result["market"] == "OTC"
        assert result["count"] == 2
        assert result["candles"][0]["time"] == 1700000000
        assert result["execution"] == "MANUAL_ONLY"
    run(scenario())


@pytest.mark.parametrize("flags", [
    {"demo": False}, {"connected": False}, {"valid": False},
])
def test_refuses_non_demo_or_invalid_sessions(flags):
    async def scenario():
        fake = FakeClient(**flags)
        client = MarketDataClient(
            ssid="demo-session-not-real",
            client_factory=lambda ssid: fake,
        )
        with pytest.raises(MarketDataError):
            await client.get_candles("EURUSD", market="NORMAL")
        assert fake.shutdown_called
    run(scenario())


def test_duplicate_provider_candle_timestamps_rejected():
    async def scenario():
        fake = FakeClient(rows=[candle(1700000000), candle(1700000000)])
        client = MarketDataClient(
            ssid="demo-session-not-real",
            client_factory=lambda ssid: fake,
        )
        with pytest.raises(MarketDataError, match="Duplicate"):
            await client.get_candles("EURUSD", market="NORMAL")
    run(scenario())


def test_provider_errors_are_sanitized():
    async def scenario():
        class Broken(FakeClient):
            async def candles(self, *args, **kwargs):
                raise RuntimeError("provider failure")
        fake = Broken()
        client = MarketDataClient(
            ssid="demo-session-not-real",
            client_factory=lambda ssid: fake,
        )
        with pytest.raises(MarketDataError, match="RuntimeError") as error:
            await client.get_candles("EURUSD", market="NORMAL")
        assert "demo-session-not-real" not in str(error.value)
    run(scenario())

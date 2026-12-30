import asyncio
from types import SimpleNamespace

import pytest

from data.market_data import MarketDataError
from data.pocket_option_market_data import PocketOptionMarketDataClient


class FakeRequest:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class FakeModel:
    @classmethod
    def model_validate(cls, data):
        return data


class FakeClient:
    def __init__(self, **kwargs):
        self.authorized_event = asyncio.Event()
        self.handlers = {}
        self.on = SimpleNamespace(
            load_history_period_fast=lambda: self._decorator("history")
        )
        self.emit = SimpleNamespace(
            load_history_period=self._load_history
        )
        self.disconnected = False

    def _decorator(self, name):
        def register(handler):
            self.handlers[name] = handler
            return handler
        return register

    async def connect(self, region):
        self.authorized_event.set()

    async def _load_history(self, request):
        rows = [
            SimpleNamespace(
                time=16320 + index * 60,
                open=1.1,
                high=1.101,
                low=1.099,
                close=1.1005,
                volume=12,
            )
            for index in range(60)
        ]
        await self.handlers["history"](
            SimpleNamespace(asset="EURUSD_otc", data=rows)
        )

    async def disconnect(self):
        self.disconnected = True


def make_client():
    clients = []

    def factory(**kwargs):
        client = FakeClient(**kwargs)
        clients.append(client)
        return client

    sdk = {
        "client_factory": factory,
        "region": "DEMO",
        "asset": "EURUSD_otc",
        "authorization": FakeModel,
        "request": FakeRequest,
        "default_init": lambda *args, **kwargs: None,
    }
    provider = PocketOptionMarketDataClient(
        session="demo-session",
        uid="123",
        is_demo="1",
        sdk_components=sdk,
        clock=lambda: 20000,
    )
    return provider, clients


def test_pocket_option_history_returns_valid_closed_candles():
    provider, clients = make_client()

    result = asyncio.run(
        provider.get_candles(
            symbol="EURUSD_OTC",
            market="OTC",
            timeframe="1m",
            limit=60,
        )
    )

    assert result["status"] == "SUCCESS"
    assert result["provider"] == "POCKET_OPTION"
    assert result["market"] == "OTC"
    assert result["count"] == 60
    assert result["gaps"] == {"runs": 0, "missingBars": 0}
    assert result["signal_ready"] is True
    assert result["execution"] == "MANUAL_ONLY"
    assert clients[0].disconnected is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"symbol": "EURUSD", "market": "NORMAL"},
        {"symbol": "GBPUSD_OTC", "market": "OTC"},
        {"symbol": "EURUSD_OTC", "market": "OTC", "timeframe": "5m"},
    ],
)
def test_pocket_option_history_rejects_unverified_market_assets_and_timeframes(kwargs):
    provider, _ = make_client()
    args = {
        "symbol": "EURUSD_OTC",
        "market": "OTC",
        "timeframe": "1m",
        "limit": 60,
    }
    args.update(kwargs)

    with pytest.raises(MarketDataError):
        asyncio.run(provider.get_candles(**args))


def test_pocket_option_history_requires_demo_credentials():
    provider, _ = make_client()
    provider.is_demo = "0"

    with pytest.raises(MarketDataError, match="PO_IS_DEMO=1"):
        asyncio.run(
            provider.get_candles("EURUSD_OTC", "OTC", "1m", 60)
        )

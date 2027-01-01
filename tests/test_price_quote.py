import asyncio

import pytest

from data.price_quote import PocketOptionPriceQuote, PriceQuoteError


class Event:
    def __init__(self):
        self.callback = None

    def __call__(self, callback):
        self.callback = callback


class Events:
    def __init__(self):
        self.connect = Event()
        self.success_auth = Event()
        self.update_close_value = Event()


class Emitter:
    def __init__(self, client):
        self.client = client

    async def auth(self, payload):
        self.client.auth_payload = payload

    async def subscribe_to_asset(self, asset):
        self.client.subscribed.append(str(getattr(asset, "value", asset)))

    async def change_asset(self, request):
        self.client.changed_asset = request


class FakeClient:
    def __init__(self, updates=None):
        self.on = Events()
        self.emit = Emitter(self)
        self.updates = updates or []
        self.subscribed = []
        self.auth_payload = None
        self.disconnect_called = False
        self.changed_asset = None

    async def connect(self, region):
        await self.on.connect.callback()
        await self.on.success_auth.callback({})
        await self.on.update_close_value.callback(self.updates)

    async def disconnect(self):
        self.disconnect_called = True


def run(coro):
    return asyncio.run(coro)


def make_quote(fake, **kwargs):
    return PocketOptionPriceQuote(
        session="demo-session",
        uid="123456",
        is_demo="1",
        timeout=0.5,
        max_age_seconds=3,
        client_factory=lambda: fake,
        clock=lambda: 1700000062,
        **kwargs,
    )


def test_latest_price_is_from_exact_normal_asset_and_fresh_tick():
    async def scenario():
        fake = FakeClient([
            {"asset": "GBPUSD", "timestamp": 1700000061, "value": 1.25},
            {"asset": "EURUSD", "timestamp": 1700000060, "value": 1.10125},
        ])
        quote = await make_quote(fake).get_latest("EURUSD", "NORMAL")
        assert quote["symbol"] == "EURUSD"
        assert quote["market"] == "NORMAL"
        assert quote["price"] == 1.10125
        assert quote["age_seconds"] == 2
        assert quote["provider"] == "pocket-option"
        assert quote["account_mode"] == "DEMO"
        assert fake.subscribed == ["EURUSD"]
        assert fake.auth_payload.is_demo == 1
        assert fake.changed_asset.period == 60
        assert str(getattr(fake.changed_asset.asset, "value", fake.changed_asset.asset)) == "EURUSD"
        assert fake.disconnect_called
    run(scenario())


def test_otc_price_uses_otc_provider_asset():
    async def scenario():
        fake = FakeClient([
            {"asset": "EURUSD_otc", "timestamp": 1700000061, "value": 1.205},
        ])
        quote = await make_quote(fake).get_latest("EURUSD", "OTC")
        assert quote["provider_symbol"] == "EURUSD_otc"
        assert quote["price"] == 1.205
        assert fake.subscribed == ["EURUSD_otc"]
        assert str(getattr(fake.changed_asset.asset, "value", fake.changed_asset.asset)) == "EURUSD_otc"
        assert fake.changed_asset.period == 60
    run(scenario())


def test_stale_price_is_rejected():
    async def scenario():
        fake = FakeClient([
            {"asset": "EURUSD", "timestamp": 1700000050, "value": 1.1},
        ])
        with pytest.raises(PriceQuoteError, match="stale"):
            await make_quote(fake).get_latest("EURUSD", "NORMAL")
        assert fake.disconnect_called
    run(scenario())


def test_missing_matching_price_times_out():
    async def scenario():
        fake = FakeClient([
            {"asset": "GBPUSD", "timestamp": 1700000061, "value": 1.25},
        ])
        with pytest.raises(PriceQuoteError, match="Timed out"):
            await make_quote(fake).get_latest("EURUSD", "NORMAL")
        assert fake.disconnect_called
    run(scenario())


def test_non_demo_credentials_are_rejected():
    async def scenario():
        quote = PocketOptionPriceQuote(session="s", uid="123", is_demo="0")
        with pytest.raises(PriceQuoteError, match="PO_IS_DEMO"):
            await quote.get_latest("EURUSD", "NORMAL")
    run(scenario())


def test_latest_price_accepts_sdk_model_tick_and_enum_asset():
    from enum import Enum

    class AssetName(Enum):
        EURUSD = "EURUSD"

    class Tick:
        asset = AssetName.EURUSD
        timestamp = 1700000061
        value = 1.1025

    async def scenario():
        fake = FakeClient([Tick()])
        quote = await make_quote(fake).get_latest("EURUSD", "NORMAL")
        assert quote["price"] == 1.1025
        assert quote["provider_symbol"] == "EURUSD"
        assert quote["market"] == "NORMAL"
        assert quote["age_seconds"] == 1
        assert fake.disconnect_called

    run(scenario())


def test_dynamic_stock_symbol_gets_fresh_otc_quote():
    async def scenario():
        fake = FakeClient([
            {"asset": "#AAPL_otc", "timestamp": 1700000061, "value": 189.25},
        ])
        quote = await make_quote(fake).get_latest("#AAPL_otc", "OTC")
        assert quote["symbol"] == "#AAPL_otc"
        assert quote["provider_symbol"] == "#AAPL_otc"
        assert quote["price"] == 189.25
        assert fake.subscribed == ["#AAPL_otc"]
        assert str(getattr(fake.changed_asset.asset, "value", fake.changed_asset.asset)) == "#AAPL_otc"
    run(scenario())


def test_dynamic_hyphenated_crypto_symbol_gets_fresh_otc_quote():
    async def scenario():
        fake = FakeClient([
            {"asset": "SOL-USD_otc", "timestamp": 1700000061, "value": 145.5},
        ])
        quote = await make_quote(fake).get_latest("SOL-USD_otc", "OTC")
        assert quote["provider_symbol"] == "SOL-USD_otc"
        assert quote["price"] == 145.5
        assert fake.subscribed == ["SOL-USD_otc"]
    run(scenario())


def test_provider_symbol_capitalization_is_preserved():
    async def scenario():
        fake = FakeClient([
            {"asset": "UKBrent_otc", "timestamp": 1700000061, "value": 81.25},
        ])
        quote = await make_quote(fake).get_latest("UKBrent", "OTC")
        assert quote["symbol"] == "UKBrent"
        assert quote["provider_symbol"] == "UKBrent_otc"
        assert fake.subscribed == ["UKBrent_otc"]
    run(scenario())


def test_otc_suffix_is_case_insensitive_but_provider_suffix_is_canonical():
    async def scenario():
        fake = FakeClient([
            {"asset": "EURUSD_otc", "timestamp": 1700000061, "value": 1.2},
        ])
        quote = await make_quote(fake).get_latest("EURUSD_OTC", "OTC")
        assert quote["provider_symbol"] == "EURUSD_otc"
        assert quote["price"] == 1.2
    run(scenario())


@pytest.mark.parametrize("symbol", ["", "bad symbol", "EUR/USD", "!", "#", "-"])
def test_invalid_quote_symbols_are_rejected(symbol):
    async def scenario():
        with pytest.raises(PriceQuoteError, match="Invalid asset symbol"):
            await make_quote(FakeClient()).get_latest(symbol, "OTC")
    run(scenario())

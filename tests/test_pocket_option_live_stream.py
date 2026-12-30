import asyncio
from types import SimpleNamespace

import pytest

from data.pocket_option_live_stream import (
    PocketOptionLiveStream,
    PocketOptionStreamError,
)


class FakeEventHook:
    def __init__(self):
        self.callback = None

    def __call__(self):
        def register(callback):
            self.callback = callback
            return callback
        return register


class FakeClient:
    def __init__(self, **kwargs):
        self.on = SimpleNamespace(
            update_close_value=FakeEventHook()
        )
        self.authorized_event = asyncio.Event()
        self.authorized_event.set()
        self.connected_region = None
        self.disconnected = False

    async def connect(self, region):
        self.connected_region = region

    async def disconnect(self):
        self.disconnected = True


class FakeAuthorization:
    @classmethod
    def model_validate(cls, payload):
        return payload


def make_sdk(client):
    captured = {}

    def default_init(target, **kwargs):
        captured["default_init"] = kwargs

    return {
        "client_factory": lambda **kwargs: client,
        "region": "DEMO",
        "asset": "EURUSD_otc",
        "authorization": FakeAuthorization,
        "default_init": default_init,
    }, captured


def test_stream_rejects_non_demo_credentials():
    stream = PocketOptionLiveStream(
        session="session",
        uid="123",
        is_demo="0",
    )

    async def scenario():
        with pytest.raises(PocketOptionStreamError, match="must equal 1"):
            async for _ in stream.connect(["EURUSD_OTC"]):
                pass

    asyncio.run(scenario())


def test_stream_rejects_unverified_asset():
    stream = PocketOptionLiveStream(
        session="session",
        uid="123",
        is_demo="1",
    )

    async def scenario():
        with pytest.raises(PocketOptionStreamError, match="Unverified"):
            async for _ in stream.connect(["GBPUSD_OTC"]):
                pass

    asyncio.run(scenario())


def test_stream_rejects_normal_market():
    stream = PocketOptionLiveStream(
        session="session",
        uid="123",
        is_demo="1",
    )

    async def scenario():
        with pytest.raises(PocketOptionStreamError, match="OTC demo"):
            async for _ in stream.connect(
                ["EURUSD_OTC"],
                market="NORMAL",
            ):
                pass

    asyncio.run(scenario())


def test_stream_connects_demo_and_yields_normalized_tick():
    async def scenario():
        client = FakeClient()
        sdk, captured = make_sdk(client)
        stream = PocketOptionLiveStream(
            session="session-value",
            uid="123",
            is_demo="1",
            sdk_components=sdk,
        )

        iterator = stream.connect(["EURUSD_OTC"])
        pending = asyncio.create_task(iterator.__anext__())

        # Allow async generator setup and connection to complete.
        await asyncio.sleep(0)

        callback = client.on.update_close_value.callback
        assert callback is not None

        await callback([
            SimpleNamespace(
                asset="EURUSD_otc",
                value=1.085,
                timestamp=1700000000,
            )
        ])

        event = await asyncio.wait_for(pending, timeout=1)

        assert event == {
            "event": "tick",
            "market": "OTC",
            "symbol": "EURUSD_OTC",
            "price": 1.085,
            "time": 1700000000,
        }
        assert client.connected_region == "DEMO"
        assert captured["default_init"]["sub_period"] == 60
        assert captured["default_init"]["sub_assets"] == ["EURUSD_otc"]

        await iterator.aclose()
        assert client.disconnected is True

    asyncio.run(scenario())


def test_stream_requires_credentials():
    stream = PocketOptionLiveStream(
        session="",
        uid="",
        is_demo="",
    )

    async def scenario():
        with pytest.raises(PocketOptionStreamError, match="required"):
            async for _ in stream.connect(["EURUSD_OTC"]):
                pass

    asyncio.run(scenario())

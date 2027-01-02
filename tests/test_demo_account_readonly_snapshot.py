import pytest

from scripts.demo_account_readonly_snapshot import collect_demo_account_snapshot


class FakeClient:
    def __init__(self, ssid, *, demo=True, payouts=None, deals=None):
        self.ssid = ssid
        self.demo = demo
        self._payouts = payouts or {"EURUSD": 87, "EURUSD_otc": 92}
        self._deals = deals or []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def is_demo(self):
        return self.demo

    async def wait_for_assets(self, timeout=60):
        return None

    async def payouts(self):
        return self._payouts

    async def closed_deals(self):
        return self._deals


@pytest.mark.asyncio
async def test_snapshot_collects_payout_and_sanitized_closed_deals():
    deals = [{
        "id": "demo-trade-1",
        "asset": "EURUSD_otc",
        "direction": "call",
        "timestamp": 1800000000,
        "expiry": 1800000060,
        "entry_price": 1.1,
        "close_price": 1.2,
        "profit": 0.9,
        "result": "win",
        "amount": 1.0,
        "account_id": "must-not-be-exported",
    }]
    result = await collect_demo_account_snapshot(
        "demo-session",
        client_factory=lambda ssid: FakeClient(ssid, deals=deals),
        expected_demo_env="1",
    )
    assert result["sdk_demo_confirmed"] is True
    assert result["payouts"]["assets"][0]["verified"] is True
    assert result["closed_deals"]["count"] == 1
    deal = result["closed_deals"]["records"][0]
    assert deal["trade_id"] == "demo-trade-1"
    assert deal["platform_result"] == "win"
    assert "amount" not in deal
    assert "account_id" not in deal
    assert result["execution_safety"]["buy_called"] is False


@pytest.mark.asyncio
async def test_refuses_when_environment_is_not_demo():
    with pytest.raises(RuntimeError, match="PO_IS_DEMO"):
        await collect_demo_account_snapshot(
            "session",
            client_factory=lambda ssid: FakeClient(ssid),
            expected_demo_env="0",
        )


@pytest.mark.asyncio
async def test_refuses_when_sdk_does_not_confirm_demo():
    with pytest.raises(RuntimeError, match="SDK does not confirm"):
        await collect_demo_account_snapshot(
            "session",
            client_factory=lambda ssid: FakeClient(ssid, demo=False),
            expected_demo_env="1",
        )


@pytest.mark.asyncio
async def test_invalid_payout_is_not_marked_verified():
    result = await collect_demo_account_snapshot(
        "session",
        client_factory=lambda ssid: FakeClient(ssid, payouts={"BAD": 120}),
        expected_demo_env="1",
    )
    assert result["payouts"]["assets"][0]["verified"] is False

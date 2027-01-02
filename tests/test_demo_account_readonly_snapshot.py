import asyncio
import json

import pytest

from scripts.demo_account_readonly_snapshot import (
    _validate_demo_ssid,
    collect_demo_account_snapshot,
)


VALID_DEMO_SSID = '42["auth",{"session":"demo-session-token-123456","isDemo":1,"uid":123456,"platform":2}]'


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


def test_snapshot_collects_payout_and_sanitized_closed_deals():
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
    result = asyncio.run(collect_demo_account_snapshot(
        VALID_DEMO_SSID,
        client_factory=lambda ssid: FakeClient(ssid, deals=deals),
        expected_demo_env="1",
    ))
    assert result["sdk_demo_confirmed"] is True
    assert result["ssid_demo_flag_confirmed"] is True
    assert result["payouts"]["assets"][0]["verified"] is True
    assert result["closed_deals"]["count"] == 1
    deal = result["closed_deals"]["records"][0]
    assert deal["trade_id"] == "demo-trade-1"
    assert deal["platform_result"] == "win"
    assert "amount" not in deal
    assert "account_id" not in deal
    assert result["execution_safety"]["buy_called"] is False


def test_refuses_when_environment_is_not_demo():
    with pytest.raises(RuntimeError, match="PO_IS_DEMO"):
        asyncio.run(collect_demo_account_snapshot(
            VALID_DEMO_SSID,
            client_factory=lambda ssid: FakeClient(ssid),
            expected_demo_env="0",
        ))


def test_refuses_when_sdk_does_not_confirm_demo():
    with pytest.raises(RuntimeError, match="SDK does not confirm"):
        asyncio.run(collect_demo_account_snapshot(
            VALID_DEMO_SSID,
            client_factory=lambda ssid: FakeClient(ssid, demo=False),
            expected_demo_env="1",
        ))


def test_invalid_payout_is_not_marked_verified():
    result = asyncio.run(collect_demo_account_snapshot(
        VALID_DEMO_SSID,
        client_factory=lambda ssid: FakeClient(ssid, payouts={"BAD": 120}),
        expected_demo_env="1",
    ))
    assert result["payouts"]["assets"][0]["verified"] is False


def test_rejects_bare_session_cookie_with_actionable_message():
    with pytest.raises(RuntimeError, match="full Socket.IO SSID"):
        _validate_demo_ssid("bare-session-cookie")


def test_rejects_browser_session_token_field():
    raw = '42["auth",{"sessionToken":"browser-token","uid":123,"isDemo":1}]'
    with pytest.raises(RuntimeError, match="sessionToken"):
        _validate_demo_ssid(raw)


def test_rejects_live_ssid_even_when_environment_secret_says_demo():
    live = '42["auth",{"session":"live-session-token-123456","isDemo":0,"uid":123}]'
    with pytest.raises(RuntimeError, match="isDemo must equal 1"):
        _validate_demo_ssid(live)


def test_rejects_malformed_json_without_echoing_secret():
    with pytest.raises(RuntimeError, match="not valid JSON"):
        _validate_demo_ssid('42["auth",not-json-secret]')

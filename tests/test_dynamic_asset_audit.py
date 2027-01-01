import asyncio

from scripts import pocket_option_dynamic_asset_audit as audit


def test_dynamic_asset_audit_includes_active_assets_regardless_of_payout(monkeypatch):
    class FakeCatalog:
        def __init__(self, timeout=45):
            assert timeout == 45

        async def fetch(self):
            return {
                "assets": [
                    {
                        "symbol": "#AAPL_otc", "name": "Apple OTC", "market": "OTC",
                        "asset_type": "stock", "is_active": True,
                        "payout_verified": True, "payout_percent": 92,
                        "sdk_symbol_declared": False, "sdk_model_compatible": True,
                    },
                    {
                        "symbol": "EURUSD", "name": "EUR/USD", "market": "NORMAL",
                        "asset_type": "currency", "is_active": False,
                        "payout_verified": True, "payout_percent": 95,
                        "sdk_model_compatible": True,
                    },
                    {
                        "symbol": "BTCUSD", "name": "Bitcoin", "market": "NORMAL",
                        "asset_type": "cryptocurrency", "is_active": True,
                        "payout_verified": True, "payout_percent": 50,
                        "sdk_model_compatible": True,
                    },
                ]
            }

    class FakeMarketDataClient:
        def __init__(self, timeout):
            assert timeout == 8

        async def get_candles(self, **kwargs):
            assert kwargs["symbol"] in {"#AAPL_otc", "BTCUSD"}
            assert kwargs["timeframe"] == "1m"
            assert kwargs["limit"] == 500
            return {
                "status": "SUCCESS",
                "provider_symbol": kwargs["symbol"],
                "candles": [{"time": index + 60} for index in range(500)],
                "gaps": {"runs": 0, "missingBars": 0},
            }

    monkeypatch.setattr(audit, "PocketOptionCatalog", FakeCatalog)
    monkeypatch.setattr(audit, "MarketDataClient", FakeMarketDataClient)

    report = asyncio.run(audit.run_audit(8, 500))

    assert report["candidate_assets"] == 2
    assert report["history_contiguous"] == 2
    assert report["signal_data_eligible"] == 2
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False
    assert {item["symbol"] for item in report["assets"]} == {"#AAPL_otc", "BTCUSD"}
    assert next(item for item in report["assets"] if item["symbol"] == "BTCUSD")["payout_percent"] == 50


def test_dynamic_asset_audit_does_not_mark_gapped_data_eligible(monkeypatch):
    class FakeCatalog:
        def __init__(self, timeout=45):
            pass

        async def fetch(self):
            return {
                "assets": [{
                    "symbol": "SOL-USD_otc", "name": "Solana OTC", "market": "OTC",
                    "asset_type": "cryptocurrency", "is_active": True,
                    "sdk_model_compatible": True,
                    "payout_verified": True, "payout_percent": 85,
                }]
            }

    class FakeMarketDataClient:
        def __init__(self, timeout):
            pass

        async def get_candles(self, **kwargs):
            assert kwargs["limit"] == 60
            return {
                "status": "SUCCESS",
                "provider_symbol": "SOL-USD_otc",
                "candles": [{"time": index + 60} for index in range(60)],
                "gaps": {"runs": 1, "missingBars": 2},
            }

    monkeypatch.setattr(audit, "PocketOptionCatalog", FakeCatalog)
    monkeypatch.setattr(audit, "MarketDataClient", FakeMarketDataClient)

    report = asyncio.run(audit.run_audit(10, 60))

    assert report["history_gapped"] == 1
    assert report["signal_data_eligible"] == 0
    assert report["assets"][0]["status"] == "HISTORY_GAPPED"
    assert report["assets"][0]["signal_data_eligible"] is False


def test_dynamic_asset_audit_distinguishes_short_history_from_gaps(monkeypatch):
    class FakeCatalog:
        def __init__(self, timeout=45):
            pass

        async def fetch(self):
            return {
                "assets": [{
                    "symbol": "EURUSD_otc", "name": "EUR/USD OTC", "market": "OTC",
                    "asset_type": "currency", "is_active": True,
                    "sdk_model_compatible": True,
                    "payout_verified": True, "payout_percent": 90,
                }]
            }

    class FakeMarketDataClient:
        def __init__(self, timeout):
            pass

        async def get_candles(self, **kwargs):
            return {
                "status": "SUCCESS",
                "provider_symbol": "EURUSD_otc",
                "candles": [{"time": index + 60} for index in range(30)],
                "gaps": {"runs": 0, "missingBars": 0},
            }

    monkeypatch.setattr(audit, "PocketOptionCatalog", FakeCatalog)
    monkeypatch.setattr(audit, "MarketDataClient", FakeMarketDataClient)

    report = asyncio.run(audit.run_audit(10, 60))

    assert report["insufficient_history"] == 1
    assert report["history_gapped"] == 0
    assert report["signal_data_eligible"] == 0
    assert report["assets"][0]["status"] == "INSUFFICIENT_HISTORY"

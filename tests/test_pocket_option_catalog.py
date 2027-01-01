import pytest

from data.pocket_option_catalog import (
    CatalogError,
    PocketOptionCatalog,
    filter_catalog,
    payout_matches,
)


def sample_catalog():
    return {
        "assets": [
            {"symbol": "EURUSD", "market": "NORMAL", "asset_type": "currency", "is_active": True, "sdk_model_compatible": True,
             "payout_percent": 92, "payout_verified": True},
            {"symbol": "GBPUSD", "market": "NORMAL", "asset_type": "currency", "is_active": True, "sdk_model_compatible": True,
             "payout_percent": 85, "payout_verified": True},
            {"symbol": "EURUSD_otc", "market": "OTC", "asset_type": "currency", "is_active": True, "sdk_model_compatible": True,
             "payout_percent": 92, "payout_verified": True},
            {"symbol": "USDJPY", "market": "NORMAL", "asset_type": "currency", "is_active": True, "sdk_model_compatible": True,
             "payout_percent": None, "payout_verified": False},
            {"symbol": "AUDUSD", "market": "NORMAL", "asset_type": "currency", "is_active": False, "sdk_model_compatible": True,
             "payout_percent": 95, "payout_verified": True},
        ]
    }


def test_filter_catalog_uses_market_and_payout_range():
    rows = filter_catalog(sample_catalog(), "NORMAL", 90, 95)
    assert [row["symbol"] for row in rows] == ["EURUSD"]


def test_filter_catalog_keeps_otc_and_normal_symbols_separate():
    rows = filter_catalog(sample_catalog(), "OTC", 90, 95)
    assert [row["symbol"] for row in rows] == ["EURUSD_otc"]


def test_assets_without_verified_payout_are_never_listed():
    rows = filter_catalog(sample_catalog(), "NORMAL", 0, 100)
    assert "USDJPY" not in [row["symbol"] for row in rows]


def test_inactive_assets_are_never_listed():
    rows = filter_catalog(sample_catalog(), "NORMAL", 0, 100)
    assert "AUDUSD" not in [row["symbol"] for row in rows]


@pytest.mark.parametrize("value", [None, -1, 101, True, 92.5, "92"])
def test_payout_matches_rejects_invalid_values(value):
    assert payout_matches(value, 90, 95) is False


def test_invalid_range_rejected():
    with pytest.raises(ValueError):
        payout_matches(92, 95, 90)


def test_catalog_requires_demo_flag():
    client = PocketOptionCatalog(session="test-session", uid="123456", is_demo="0")
    with pytest.raises(CatalogError, match="DEMO-only"):
        import asyncio
        asyncio.run(client.fetch())



def test_model_incompatible_assets_are_never_offered():
    catalog = sample_catalog()
    catalog["assets"].append({
        "symbol": "EURJPY", "market": "NORMAL", "asset_type": "currency", "is_active": True,
        "sdk_model_compatible": False, "payout_percent": 95, "payout_verified": True,
    })
    rows = filter_catalog(catalog, "NORMAL", 90, 100)
    assert "EURJPY" not in [row["symbol"] for row in rows]



def test_dynamic_sdk_model_compatible_symbols_are_not_rejected_by_catalogue_filter():
    catalog = sample_catalog()
    catalog["assets"].append({
        "symbol": "#AAPL_otc", "market": "OTC", "asset_type": "stock",
        "is_active": True, "sdk_model_compatible": True, "payout_percent": 92,
        "payout_verified": True, "sdk_symbol_declared": False,
    })
    rows = filter_catalog(catalog, "OTC", 70, 100)
    assert "#AAPL_otc" in [row["symbol"] for row in rows]


def test_all_active_sdk_model_compatible_asset_types_are_offered():
    catalog = sample_catalog()
    catalog["assets"].extend([
        {"symbol": "AAPL", "market": "NORMAL", "asset_type": "stock",
         "is_active": True, "sdk_model_compatible": True, "payout_percent": 95,
         "payout_verified": True},
        {"symbol": "BTCUSD", "market": "NORMAL", "asset_type": "cryptocurrency",
         "is_active": True, "sdk_model_compatible": True, "payout_percent": 95,
         "payout_verified": True},
    ])
    rows = filter_catalog(catalog, "NORMAL", 90, 100)
    assert {row["symbol"] for row in rows} == {"EURUSD", "AAPL", "BTCUSD"}

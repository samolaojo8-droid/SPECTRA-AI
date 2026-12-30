from types import SimpleNamespace

import pytest

from data.pocket_option_adapter import (
    PocketOptionDataError,
    PocketOptionTickNormalizer,
)


def make_item(asset="EURUSD_otc", value=1.085, timestamp=1700000000):
    return SimpleNamespace(
        asset=asset,
        value=value,
        timestamp=timestamp,
    )


def test_normalizer_accepts_only_verified_otc_asset():
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    assert normalizer.asset == "EURUSD_otc"
    assert normalizer.market == "OTC"

    with pytest.raises(ValueError, match="Unverified"):
        PocketOptionTickNormalizer("GBPUSD_otc")


def test_normalizer_rejects_normal_market_until_verified():
    with pytest.raises(ValueError, match="Only the verified OTC"):
        PocketOptionTickNormalizer("EURUSD_otc", market="NORMAL")


def test_normalize_item_returns_stream_coordinator_contract():
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    event = normalizer.normalize_item(make_item())

    assert event == {
        "event": "tick",
        "market": "OTC",
        "symbol": "EURUSD_OTC",
        "price": 1.085,
        "time": 1700000000,
    }


def test_normalize_items_filters_other_assets():
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    events = normalizer.normalize_items([
        make_item(),
        make_item(asset="GBPUSD_otc"),
    ])

    assert len(events) == 1
    assert events[0]["symbol"] == "EURUSD_OTC"


@pytest.mark.parametrize(
    "value",
    [None, 0, -1, float("nan"), float("inf"), True, "invalid"],
)
def test_normalizer_rejects_invalid_prices(value):
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    with pytest.raises(PocketOptionDataError, match="price"):
        normalizer.normalize_item(make_item(value=value))


@pytest.mark.parametrize(
    "timestamp",
    [None, 0, -1, float("nan"), float("inf"), True, "invalid",
     1700000000000],
)
def test_normalizer_rejects_invalid_timestamps(timestamp):
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    with pytest.raises(PocketOptionDataError, match="timestamp|seconds"):
        normalizer.normalize_item(make_item(timestamp=timestamp))


def test_normalizer_rejects_missing_asset():
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    with pytest.raises(PocketOptionDataError, match="missing asset"):
        normalizer.normalize_item(SimpleNamespace(value=1.0, timestamp=1700000000))


def test_normalizer_rejects_missing_collection():
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    with pytest.raises(PocketOptionDataError, match="collection"):
        normalizer.normalize_items(None)


def test_normalize_items_returns_empty_for_unrelated_assets():
    normalizer = PocketOptionTickNormalizer("EURUSD_otc")

    assert normalizer.normalize_items([
        make_item(asset="GBPUSD_otc"),
    ]) == []

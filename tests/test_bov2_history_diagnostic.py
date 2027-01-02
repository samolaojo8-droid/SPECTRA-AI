import asyncio

import pytest

from scripts.bov2_history_diagnostic import (
    assess_candles, build_bov2_ssid, fetch_paginated_candles, parse_targets,
    targets_from_catalog, validate_candle_limit,
)


def test_parse_default_style_targets_and_preserve_provider_case():
    assert parse_targets("EURGBP_otc@OTC,UKBrent_otc@OTC,#AAPL_otc@OTC") == [
        ("EURGBP_otc", "OTC"), ("UKBrent_otc", "OTC"), ("#AAPL_otc", "OTC")
    ]


@pytest.mark.parametrize("value", ["EURUSD@OTC", "EURUSD_otc@NORMAL", "EUR/USD@OTC", "EURUSD@BAD", ""])
def test_reject_invalid_market_symbol_pairs(value):
    with pytest.raises(ValueError):
        parse_targets(value)


def test_assess_500_contiguous_candles_as_eligible():
    rows = [{"time": 1_700_000_040 + index * 60} for index in range(500)]
    result = assess_candles(rows, 500)
    assert result["status"] == "HISTORY_CONTIGUOUS"
    assert result["candles_received"] == 500
    assert result["gap_runs"] == 0
    assert result["missing_bars"] == 0
    assert result["signal_data_eligible"] is True


def test_assess_short_history_as_insufficient():
    rows = [{"time": 1_700_000_040 + index * 60} for index in range(150)]
    result = assess_candles(rows, 500)
    assert result["status"] == "INSUFFICIENT_HISTORY"
    assert result["signal_data_eligible"] is False


def test_assess_gapped_history_as_ineligible():
    rows = [{"time": 1_700_000_040 + index * 60} for index in range(499)]
    rows.append({"time": 1_700_000_040 + 501 * 60})
    result = assess_candles(rows, 500)
    assert result["status"] == "HISTORY_GAPPED"
    assert result["gap_runs"] == 1
    assert result["missing_bars"] == 2
    assert result["signal_data_eligible"] is False


def test_assess_duplicate_or_unaligned_timestamps_as_invalid():
    duplicate = [{"time": 1_700_000_040}, {"time": 1_700_000_040}]
    unaligned = [{"time": 1_700_000_041}]
    assert assess_candles(duplicate, 2)["status"] == "INVALID_HISTORY"
    assert assess_candles(unaligned, 1)["status"] == "INVALID_HISTORY"


def test_empty_history_is_distinct_from_insufficient_history():
    assert assess_candles([], 500)["status"] == "NO_HISTORICAL_CANDLES"


def test_build_bov2_ssid_from_raw_session_and_uid():
    import json
    ssid = build_bov2_ssid("session-token-value", "123456")
    assert ssid.startswith('42["auth",')
    payload = json.loads(ssid[2:])
    assert payload[0] == "auth"
    assert payload[1] == {
        "session": "session-token-value", "isDemo": 1, "uid": 123456,
        "platform": 2, "isFastHistory": True, "isOptimized": True,
    }


def test_build_bov2_ssid_does_not_double_wrap_full_packet():
    full = '42["auth",{"session":"session-token-value","uid":123456,"isDemo":1}]'
    assert build_bov2_ssid(full, "") == full


def test_build_bov2_ssid_rejects_missing_or_invalid_uid():
    with pytest.raises(ValueError, match="PO_UID"):
        build_bov2_ssid("session-token-value", "")
    with pytest.raises(ValueError, match="PO_UID"):
        build_bov2_ssid("session-token-value", "abc")


class FakeHistoryClient:
    def __init__(self):
        self.calls = []

    async def get_server_time(self):
        return 1_700_000_040 + 500 * 60

    async def get_candles_advanced(self, symbol, period, *, offset, time):
        self.calls.append((symbol, period, offset, time))
        # Return the requested page as 140 minute bars, with 2-bar overlap.
        start = time - offset + 60
        return [{"time": start + i * 60} for i in range(140)]


def test_advanced_history_walks_back_with_overlapping_pages_and_deduplicates():
    client = FakeHistoryClient()
    rows = asyncio.run(fetch_paginated_candles(client, "EURGBP_otc", 500, 10))
    assert len(client.calls) == 4
    assert all(call[1] == 60 and call[2] == 140 * 60 for call in client.calls)
    assert client.calls[1][3] == client.calls[0][3] - 138 * 60
    assert len(rows) == 500
    assert len({row["time"] for row in rows}) == 500
    assert rows == sorted(rows, key=lambda row: row["time"])


def test_advanced_history_rejects_invalid_page_configuration():
    with pytest.raises(ValueError):
        asyncio.run(fetch_paginated_candles(FakeHistoryClient(), "EURGBP_otc", 500, 10,
                                            page_candles=2, overlap=2))



def test_targets_from_catalogue_includes_all_active_model_compatible_assets_without_payout_filter():
    catalogue = {"assets": [
        {"symbol": "EURGBP_otc", "market": "OTC", "is_active": True,
         "sdk_model_compatible": True, "payout_percent": 45, "payout_verified": True},
        {"symbol": "#AAPL_otc", "market": "OTC", "is_active": True,
         "sdk_model_compatible": True, "payout_percent": 0, "payout_verified": True},
        {"symbol": "UKBrent", "market": "NORMAL", "is_active": True,
         "sdk_model_compatible": True, "payout_verified": False},
        {"symbol": "INACTIVE_otc", "market": "OTC", "is_active": False,
         "sdk_model_compatible": True},
        {"symbol": "UNSUPPORTED_otc", "market": "OTC", "is_active": True,
         "sdk_model_compatible": False},
    ]}
    assert targets_from_catalog(catalogue) == [
        ("UKBrent", "NORMAL"), ("#AAPL_otc", "OTC"), ("EURGBP_otc", "OTC")
    ]


def test_targets_from_catalogue_adds_otc_suffix_and_deduplicates():
    catalogue = {"assets": [
        {"symbol": "EURUSD", "market": "OTC", "is_active": True,
         "sdk_model_compatible": True},
        {"symbol": "EURUSD_otc", "market": "OTC", "is_active": True,
         "sdk_model_compatible": True},
    ]}
    assert targets_from_catalog(catalogue) == [("EURUSD_otc", "OTC")]


def test_targets_from_empty_catalogue_fail_closed():
    with pytest.raises(ValueError, match="No active"):
        targets_from_catalog({"assets": []})


@pytest.mark.parametrize("value", [60, 500, 1000, 1500, 3000])
def test_candle_limit_accepts_published_workflow_depths(value):
    assert validate_candle_limit(value) == value


@pytest.mark.parametrize("value", [59, 3001])
def test_candle_limit_rejects_out_of_range_values(value):
    with pytest.raises(ValueError, match="between 60 and 3000"):
        validate_candle_limit(value)

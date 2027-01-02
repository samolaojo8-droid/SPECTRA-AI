import pytest

from research.demo_settlement_matcher import match_demo_settlements


def signal(asset="EURUSD", direction="BUY", entry=1800000060, expiry=1800000120):
    return {
        "symbol": asset,
        "market": "NORMAL",
        "direction": direction,
        "entry_time_utc_epoch": entry,
        "expiry_time_utc_epoch": expiry,
        "strategy": {
            "name": "original_four_indicator_confluence",
            "indicator_snapshot": {"available": True, "rsi14": 58.0},
        },
    }


def deal(asset="EURUSD", direction="call", entry=1800000060, expiry=1800000120, result="win"):
    return {
        "trade_id": "DEMO-1",
        "asset": asset,
        "direction": direction,
        "timestamp": entry,
        "expiry": expiry,
        "platform_result": result,
        "profit": 0.9,
        "verified_as_closed_deal": True,
    }


def snapshot(deals):
    return {
        "sdk_demo_confirmed": True,
        "environment_demo_confirmed": True,
        "retrieved_at": "2027-01-02T10:00:00+00:00",
        "closed_deals": {"records": deals},
    }


def test_exact_match_links_verified_platform_outcome_and_diagnostics():
    report = match_demo_settlements([signal()], snapshot([deal()]))

    assert report["summary"]["uniquely_matched"] == 1
    match = report["matched_trades"][0]
    assert match["outcome"] == "WIN"
    assert match["platform_settlement_verified"] is True
    assert match["diagnostics"]["rsi14"] == 58.0
    assert match["strategy_family"] == "original_four_indicator_confluence"


def test_otc_asset_aliases_match():
    report = match_demo_settlements(
        [signal("EURUSD-OTC")],
        snapshot([deal("EURUSD_otc")]),
    )
    assert report["summary"]["uniquely_matched"] == 1


def test_mismatched_direction_or_expiry_does_not_match():
    report = match_demo_settlements(
        [signal()],
        snapshot([deal(direction="put"), deal(entry=1800000060, expiry=1800000300)]),
    )
    assert report["summary"]["uniquely_matched"] == 0
    assert report["summary"]["unmatched_signals"] == 1
    assert report["summary"]["unmatched_closed_deals"] == 2


def test_ambiguous_candidates_are_not_guessed():
    report = match_demo_settlements(
        [signal()],
        snapshot([deal("EURUSD", "call"), deal("EURUSD", "call", result="loss")]),
    )
    assert report["summary"]["ambiguous_signals"] == 1
    assert report["summary"]["uniquely_matched"] == 0


def test_only_confirmed_demo_snapshot_is_accepted():
    invalid = snapshot([deal()])
    invalid["sdk_demo_confirmed"] = False
    with pytest.raises(ValueError, match="DEMO"):
        match_demo_settlements([signal()], invalid)


def test_profit_fallback_maps_outcome_when_platform_result_missing():
    raw = deal()
    raw["platform_result"] = None
    raw["profit"] = -1.0
    report = match_demo_settlements([signal()], snapshot([raw]))
    assert report["matched_trades"][0]["outcome"] == "LOSS"


def test_epoch_parser_normalizes_milliseconds():
    from research.demo_settlement_matcher import _epoch

    assert _epoch(1800000060000) == 1800000060


def test_matcher_emits_flat_autopsy_input_record():
    report = match_demo_settlements([signal()], snapshot([deal()]))
    row = report["autopsy_input_records"][0]

    assert row["outcome"] == "WIN"
    assert row["strategy_family"] == "original_four_indicator_confluence"
    assert row["diagnostics"]["rsi14"] == 58.0
    assert row["platform_settlement_verified"] is True


def test_epoch_parser_normalizes_numeric_millisecond_strings():
    from research.demo_settlement_matcher import _epoch

    assert _epoch("1800000060000") == 1800000060

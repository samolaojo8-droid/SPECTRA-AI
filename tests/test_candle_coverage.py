import pytest

from scripts.build_candles import analyze_candle_coverage


BUCKET_START = 1800000000


def make_ticks(offsets):
    return [
        {"timestamp": BUCKET_START + offset}
        for offset in offsets
    ]


def test_adequate_coverage_is_qualified():
    result = analyze_candle_coverage(
        bucket_ticks=make_ticks([5, 15, 25, 35, 45, 55]),
        bucket_start=BUCKET_START,
        timeframe="1m",
        boundary_complete=True,
    )

    assert result["coverage_status"] == "QUALIFIED"
    assert result["backtest_eligible"] is True
    assert result["coverage_failures"] == []


def test_excessive_internal_gap_is_rejected():
    result = analyze_candle_coverage(
        bucket_ticks=make_ticks([5, 15, 45]),
        bucket_start=BUCKET_START,
        timeframe="1m",
        boundary_complete=True,
    )

    assert result["coverage_status"] == "NOT_QUALIFIED"
    assert result["backtest_eligible"] is False
    assert "EXCESSIVE_OBSERVATION_GAP" in result["coverage_failures"]


def test_insufficient_tick_count_is_rejected():
    result = analyze_candle_coverage(
        bucket_ticks=make_ticks([10, 20]),
        bucket_start=BUCKET_START,
        timeframe="1m",
        boundary_complete=True,
    )

    assert result["coverage_status"] == "NOT_QUALIFIED"
    assert result["backtest_eligible"] is False
    assert "INSUFFICIENT_TICK_COUNT" in result["coverage_failures"]


def test_incomplete_boundary_is_rejected():
    result = analyze_candle_coverage(
        bucket_ticks=make_ticks([5, 15, 25, 35, 45, 55]),
        bucket_start=BUCKET_START,
        timeframe="1m",
        boundary_complete=False,
    )

    assert result["coverage_status"] == "NOT_QUALIFIED"
    assert result["backtest_eligible"] is False
    assert "INCOMPLETE_COLLECTION_BOUNDARY" in result["coverage_failures"]
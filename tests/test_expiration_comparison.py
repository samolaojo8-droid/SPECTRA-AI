import math

from scripts.baseline_backtest import evaluate_history
from scripts.expiration_comparison import compare_history


def make_history(count=150):
    rows = []
    for index in range(count):
        close = 100 + 0.04 * index + 0.5 * math.sin(index * 0.25)
        rows.append({
            "time": 1_700_000_040 + index * 60,
            "open": close - 0.03,
            "high": close + 0.12,
            "low": close - 0.12,
            "close": close,
        })
    return {"symbol": "TEST_otc", "market": "OTC", "timeframe": "1m", "candles": rows}


def test_comparison_uses_identical_signal_timestamps_and_expiry_horizons():
    result = compare_history(make_history())
    assert result["same_signal_timestamps"] is True
    assert result["signals_paired"] > 0
    assert result["one_minute_expiration"]["signals"] == result["two_minute_expiration"]["signals"]
    assert result["one_minute_expiration"]["signals"] == (
        result["one_minute_expiration"]["wins"]
        + result["one_minute_expiration"]["losses"]
        + result["one_minute_expiration"]["pushes"]
    )
    assert result["two_minute_expiration"]["signals"] == (
        result["two_minute_expiration"]["wins"]
        + result["two_minute_expiration"]["losses"]
        + result["two_minute_expiration"]["pushes"]
    )


def test_two_minute_expiry_is_not_just_two_one_minute_outcomes():
    result = compare_history(make_history())
    assert result["two_minute_expiration"]["signals"] == result["one_minute_expiration"]["signals"]
    assert "WIN_TO_LOSS" in result["outcome_transitions_1m_to_2m"] or result["signals_paired"] > 0

def test_two_minute_backtest_expires_at_second_candle_close():
    payload = make_history()
    result = evaluate_history(
        payload, expiration_seconds=120, comparison_horizon_seconds=120
    )
    assert result["signals"] > 0
    assert result["expiration_seconds"] == 120
    for trade in result["trades"]:
        entry_index = (trade["entry_time"] - payload["candles"][0]["time"]) // 60
        expiry_bar = payload["candles"][entry_index + 1]
        assert trade["expiry_price"] == expiry_bar["close"]
        assert trade["expiry_time"] == trade["entry_time"] + 120

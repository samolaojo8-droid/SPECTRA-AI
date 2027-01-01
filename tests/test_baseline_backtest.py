import pytest

from scripts.baseline_backtest import evaluate_history, validate_history


def make_history(count=130, trend=0.1):
    rows = []
    for index in range(count):
        close = 100 + index * trend
        rows.append({
            "time": 1_700_000_040 + index * 60,
            "open": close - 0.02,
            "high": close + 0.10,
            "low": close - 0.10,
            "close": close,
        })
    return {"symbol": "TEST_otc", "market": "OTC", "timeframe": "1m", "candles": rows}


def test_backtest_rejects_gapped_history():
    payload = make_history()
    payload["candles"].pop(70)
    with pytest.raises(ValueError, match="Gapped"):
        validate_history(payload)


def test_backtest_requires_minimum_history():
    with pytest.raises(ValueError, match="At least 102"):
        validate_history(make_history(101))


def test_backtest_uses_next_bar_open_and_close_for_outcome():
    rows = []
    for index in range(130):
        close = 100 + 0.04 * index + 0.5 * __import__("math").sin(index * 0.25)
        rows.append({
            "time": 1_700_000_040 + index * 60,
            "open": close - 0.03,
            "high": close + 0.12,
            "low": close - 0.12,
            "close": close,
        })
    payload = {"symbol": "TEST_otc", "market": "OTC", "timeframe": "1m", "candles": rows}
    result = evaluate_history(payload)
    assert result["signals"] > 0
    assert result["timeframe"] == "1m"
    assert result["expiration_seconds"] == 60
    assert result["payout_used"] is False
    assert result["research_only"] is True
    assert result["trading_enabled"] is False
    assert result["orders_placed"] is False
    for trade in result["trades"]:
        entry = payload["candles"][(trade["entry_time"] - payload["candles"][0]["time"]) // 60]
        assert trade["entry_price"] == entry["open"]
        assert trade["expiry_price"] == entry["close"]
        assert trade["expiry_time"] == trade["entry_time"] + 60


def test_backtest_reports_pushes_separately_from_win_rate():
    payload = make_history(130, trend=0)
    result = evaluate_history(payload)
    assert result["wins"] + result["losses"] + result["pushes"] == result["signals"]
    assert result["win_rate_excluding_pushes_percent"] is None or 0 <= result["win_rate_excluding_pushes_percent"] <= 100

def test_backtest_accepts_provider_timestamp_field():
    payload = make_history(130)
    for row in payload["candles"]:
        row["timestamp"] = row.pop("time")
    normalized = validate_history(payload)
    assert len(normalized) == 130
    assert normalized[0]["time"] == 1_700_000_040

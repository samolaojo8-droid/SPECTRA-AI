import math

import pytest

from scripts.trend_pullback_backtest import (
    calculate_signals, classify, evaluate_history, validate_history,
)


def make_history(count=150):
    rows = []
    for i in range(count):
        close = 100 + i * 0.03 + math.sin(i * 0.31) * 0.35
        rows.append({
            "timestamp": 1_700_000_040 + i * 60,
            "open": close - 0.02,
            "high": close + 0.15,
            "low": close - 0.15,
            "close": close,
        })
    return {"symbol": "TEST_otc", "market": "OTC", "timeframe": "1m", "candles": rows}


def test_accepts_provider_timestamp_and_normalizes():
    rows = validate_history(make_history())
    assert len(rows) == 150
    assert "time" in rows[0]


def test_rejects_gaps():
    payload = make_history()
    payload["candles"].pop(80)
    with pytest.raises(ValueError, match="Gapped"):
        validate_history(payload)


def test_rejects_bad_ohlc():
    payload = make_history()
    payload["candles"][10]["high"] = 1
    with pytest.raises(ValueError, match="high"):
        validate_history(payload)


def test_outcome_classification():
    assert classify("BUY", 10, 11) == "WIN"
    assert classify("BUY", 10, 9) == "LOSS"
    assert classify("SELL", 10, 9) == "WIN"
    assert classify("SELL", 10, 10) == "PUSH"


def test_expiration_reports_are_research_only_and_include_three_minutes():
    report = evaluate_history(make_history())
    assert set(report["expiration_results"]) == {"60", "120", "180"}
    assert set(report["paired_expiration_results"]) == {"60", "120", "180"}
    assert report["same_signal_timestamps_for_paired_results"] is True
    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False
    for seconds in ("60", "120", "180"):
        summary = report["paired_expiration_results"][seconds]
        assert summary["wins"] + summary["losses"] + summary["pushes"] == summary["signals"]


def test_signal_confirmation_never_uses_unclosed_future_candles():
    payload = make_history(150)
    signals = calculate_signals(validate_history(payload))
    for signal in signals:
        assert signal["fractal_confirmed_at"] == signal["signal_time"]
        assert signal["pullback_index"] == signal["signal_index"] - 2

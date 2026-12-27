import numpy as np
import pandas as pd
import pytest

from engine.indicators import validate_candles, analyze


def make_candles(count=100):
    prices = np.linspace(1.1000, 1.1500, count)

    return pd.DataFrame({
        "time": pd.date_range(
            "2026-01-01",
            periods=count,
            freq="min",
        ),
        "open": prices - 0.0002,
        "high": prices + 0.0005,
        "low": prices - 0.0005,
        "close": prices,
    })


def test_valid_candles_are_accepted():
    candles = make_candles()

    result = validate_candles(candles)

    assert result is not None


def test_insufficient_candles_are_rejected():
    candles = make_candles(20)

    with pytest.raises((ValueError, TypeError)):
        validate_candles(candles)


def test_missing_ohlc_column_is_rejected():
    candles = make_candles()
    candles = candles.drop(columns=["high"])

    with pytest.raises((ValueError, KeyError)):
        validate_candles(candles)


def test_invalid_ohlc_relationship_is_rejected():
    candles = make_candles()

    candles.loc[50, "high"] = candles.loc[50, "low"] - 1

    with pytest.raises((ValueError, AssertionError)):
        validate_candles(candles)


def test_indicator_analysis_returns_expected_fields():
    candles = make_candles()

    result = analyze(candles)

    assert "ema20" in result
    assert "ema50" in result
    assert "rsi" in result
    assert "trend" in result


def test_ema_values_are_numeric():
    result = analyze(make_candles())

    assert np.isfinite(result["ema20"])
    assert np.isfinite(result["ema50"])


def test_rsi_is_within_valid_range():
    result = analyze(make_candles())

    assert 0 <= result["rsi"] <= 100


def test_analysis_reports_candle_count():
    candles = make_candles()

    result = analyze(candles)

    assert result["candle_count"] == len(candles)
import numpy as np
import pandas as pd
import pytest

from engine.strategy import StrategyEngine


def make_candles(count=100):
    """Generate valid OHLC candles for strategy testing."""
    candles = []

    for i in range(count):
        base = 100 + np.sin(i / 3) * 2 + i * 0.02

        open_price = base
        close_price = base + 0.3
        high = close_price + 0.5
        low = open_price - 0.5

        candles.append({
            "open": open_price,
            "high": high,
            "low": low,
            "close": close_price,
        })

    return candles


def make_indicators(candles, ema20=105, ema50=100, rsi=58):
    return {
        "ema20": ema20,
        "ema50": ema50,
        "rsi": rsi,
        "price": candles[-1]["close"],
    }


class TestStrategyEngine:

    def test_insufficient_candles_returns_no_trade(self):
        result = StrategyEngine.analyze(
            make_candles(30), {}
        )

        assert result["signal"] == "NO TRADE"
        assert result["qualified"] is False
        assert "INSUFFICIENT_CANDLE_HISTORY" in result["reasons"]

    def test_missing_ohlc_column_returns_no_trade(self):
        candles = make_candles()
        candles = [
            {k: v for k, v in candle.items() if k != "open"}
            for candle in candles
        ]

        result = StrategyEngine.analyze(candles, {})

        assert result["signal"] == "NO TRADE"
        assert "INVALID_CANDLE_STRUCTURE" in result["reasons"]

    def test_invalid_price_data_is_rejected(self):
        candles = make_candles()
        candles[-1]["close"] = float("nan")

        result = StrategyEngine.analyze(
            candles,
            {
                "ema20": 105,
                "ema50": 100,
                "rsi": 58,
                "price": 102,
            },
        )

        assert result["signal"] == "NO TRADE"
        assert "INVALID_PRICE_DATA" in result["reasons"]

    def test_inconsistent_candle_is_rejected(self):
        candles = make_candles()
        candles[-1]["high"] = 1

        result = StrategyEngine.analyze(
            candles,
            make_indicators(candles),
        )

        assert result["signal"] == "NO TRADE"
        assert "INCONSISTENT_CANDLE_DATA" in result["reasons"]

    def test_invalid_indicator_type_is_rejected(self):
        candles = make_candles()

        result = StrategyEngine.analyze(candles, None)

        assert result["signal"] == "NO TRADE"
        assert "INVALID_INDICATOR_DATA" in result["reasons"]

    def test_missing_indicator_is_rejected(self):
        candles = make_candles()

        result = StrategyEngine.analyze(
            candles,
            {"ema20": 105, "ema50": 100},
        )

        assert result["signal"] == "NO TRADE"
        assert "MISSING_INDICATORS" in result["reasons"]

    def test_invalid_rsi_is_rejected(self):
        candles = make_candles()

        indicators = make_indicators(candles, rsi=120)

        result = StrategyEngine.analyze(candles, indicators)

        assert result["signal"] == "NO TRADE"
        assert "INVALID_RSI" in result["reasons"]

    def test_non_finite_indicator_is_rejected(self):
        candles = make_candles()

        indicators = make_indicators(candles)
        indicators["ema20"] = float("inf")

        result = StrategyEngine.an
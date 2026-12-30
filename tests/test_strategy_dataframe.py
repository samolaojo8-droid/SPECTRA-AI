import numpy as np
import pandas as pd

from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine


def make_candles(count=100):
    candles = []
    for i in range(count):
        close = (
            1.1000
            + i * 0.000035
            + 0.00025 * np.sin(i / 5)
            + 0.00008 * np.sin(i / 2)
        )
        open_price = close - 0.00003 * np.cos(i)
        candles.append({
            "time": 1700000000 + i * 60,
            "open": open_price,
            "high": max(open_price, close) + 0.00015,
            "low": min(open_price, close) - 0.00015,
            "close": close,
        })
    return candles


def test_strategy_accepts_dataframe_from_analysis_pipeline():
    candles = make_candles()
    dataframe = pd.DataFrame(candles)
    indicators = IndicatorEngine().analyze(dataframe)

    result = StrategyEngine.analyze(dataframe, indicators)

    assert result["signal"] in ("BUY", "SELL", "WAIT", "NO TRADE")
    assert "INSUFFICIENT_CANDLE_HISTORY" not in result["reasons"]


def test_strategy_still_accepts_list_of_candle_dictionaries():
    candles = make_candles()
    indicators = IndicatorEngine().analyze(pd.DataFrame(candles))

    result = StrategyEngine.analyze(candles, indicators)

    assert result["signal"] in ("BUY", "SELL", "WAIT", "NO TRADE")
    assert "INSUFFICIENT_CANDLE_HISTORY" not in result["reasons"]


def test_dataframe_and_list_inputs_produce_same_strategy_result():
    candles = make_candles()
    dataframe = pd.DataFrame(candles)
    indicators = IndicatorEngine().analyze(dataframe)

    dataframe_result = StrategyEngine.analyze(dataframe, indicators)
    list_result = StrategyEngine.analyze(candles, indicators)

    assert dataframe_result == list_result


def _manual_indicators(candles, direction="BUY", rsi=60):
    price = float(candles[-1]["close"])
    if direction == "BUY":
        ema20, ema50 = price - 0.0001, price - 0.0002
    else:
        ema20, ema50 = price + 0.0001, price + 0.0002
    return {
        "price": price,
        "ema20": ema20,
        "ema50": ema50,
        "rsi": float(rsi),
    }


def test_strict_confluence_buy_requires_all_four_components(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(
        StrategyEngine,
        "_market_structure",
        staticmethod(lambda df: "BULLISH"),
    )

    result = StrategyEngine.analyze(
        candles,
        _manual_indicators(candles, "BUY", 60),
    )

    assert result["signal"] == "BUY"
    assert result["qualified"] is True
    assert result["score"] == 100
    assert all(check["passed"] for check in result["checks"].values())


def test_strict_confluence_sell_requires_all_four_components(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(
        StrategyEngine,
        "_market_structure",
        staticmethod(lambda df: "BEARISH"),
    )

    result = StrategyEngine.analyze(
        candles,
        _manual_indicators(candles, "SELL", 40),
    )

    assert result["signal"] == "SELL"
    assert result["qualified"] is True
    assert result["score"] == 100


def test_strict_confluence_waits_when_rsi_disagrees(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(
        StrategyEngine,
        "_market_structure",
        staticmethod(lambda df: "BULLISH"),
    )

    result = StrategyEngine.analyze(
        candles,
        _manual_indicators(candles, "BUY", 75),
    )

    assert result["signal"] == "WAIT"
    assert result["qualified"] is False
    assert result["checks"]["rsi14"]["passed"] is False
    assert result["score"] == 75


def test_strict_confluence_waits_when_fractal_structure_disagrees(monkeypatch):
    candles = make_candles()
    monkeypatch.setattr(
        StrategyEngine,
        "_market_structure",
        staticmethod(lambda df: "BEARISH"),
    )

    result = StrategyEngine.analyze(
        candles,
        _manual_indicators(candles, "BUY", 60),
    )

    assert result["signal"] == "WAIT"
    assert result["qualified"] is False
    assert result["checks"]["williams_fractals"]["passed"] is False
    assert result["score"] == 75


def test_strict_confluence_waits_when_ema_stack_is_not_aligned(monkeypatch):
    candles = make_candles()
    indicators = _manual_indicators(candles, "BUY", 60)
    indicators["ema20"] = indicators["price"] + 0.0001
    indicators["ema50"] = indicators["price"] - 0.0002
    monkeypatch.setattr(
        StrategyEngine,
        "_market_structure",
        staticmethod(lambda df: "BULLISH"),
    )

    result = StrategyEngine.analyze(candles, indicators)

    assert result["signal"] == "WAIT"
    assert result["qualified"] is False
    assert result["checks"]["ema20"]["passed"] is False
    assert result["checks"]["ema50"]["passed"] is False

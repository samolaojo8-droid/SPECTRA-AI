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

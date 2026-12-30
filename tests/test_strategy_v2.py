import numpy as np
import pandas as pd
import pytest

from research.strategy_v2 import (
    STRATEGY_FAMILIES,
    build_strategy,
)


def candles(count=120):
    rows = []
    for i in range(count):
        close = 1.0 + i * 0.0001 + 0.0004 * np.sin(i / 4)
        open_price = close - 0.00008
        rows.append({
            "time": 1767268800 + i * 60,
            "open": open_price,
            "high": max(open_price, close) + 0.00015,
            "low": min(open_price, close) - 0.00015,
            "close": close,
        })
    return rows


@pytest.mark.parametrize("name", list(STRATEGY_FAMILIES))
def test_each_v2_family_returns_standard_research_result(name):
    result = build_strategy(name).analyze(candles(), {})
    assert result["strategy_name"] == name
    assert result["research_only"] is True
    assert result["signal"] in ("BUY", "SELL", "WAIT")
    assert 0 <= result["score"] <= 100
    assert isinstance(result["qualified"], bool)
    assert isinstance(result["reasons"], list)
    assert isinstance(result["checks"], dict)


@pytest.mark.parametrize("name", list(STRATEGY_FAMILIES))
def test_each_v2_family_accepts_dataframe_and_list(name):
    rows = candles()
    strategy = build_strategy(name)
    from_list = strategy.analyze(rows, {})
    from_frame = strategy.analyze(pd.DataFrame(rows), {})
    assert from_list["signal"] == from_frame["signal"]
    assert from_list["score"] == from_frame["score"]
    assert from_list["strategy_name"] == from_frame["strategy_name"]


def test_unknown_strategy_family_is_rejected():
    with pytest.raises(ValueError, match="Unknown Strategy Research v2"):
        build_strategy("not_a_strategy")


def test_insufficient_history_is_rejected():
    with pytest.raises(ValueError, match="At least 60"):
        build_strategy("trend_pullback").analyze(candles(30), {})

 
def test_breakout_retest_can_qualify_after_breakout_and_retest():
    rows = [
        {
            "time": 1767268800 + i * 60,
            "open": 1.0,
            "high": 1.0005,
            "low": 0.9995,
            "close": 1.0,
        }
        for i in range(120)
    ]

    # Previous candle breaks above the 20-candle reference range.
    rows[-2] = {
        "time": 1767268800 + 118 * 60,
        "open": 1.0004,
        "high": 1.0011,
        "low": 1.0003,
        "close": 1.0010,
    }

    # Latest candle retests the old resistance and closes back above it.
    rows[-1] = {
        "time": 1767268800 + 119 * 60,
        "open": 1.0006,
        "high": 1.0010,
        "low": 1.0004,
        "close": 1.0009,
    }

    result = build_strategy("breakout_retest").analyze(rows, {})

    assert result["signal"] == "BUY"
    assert result["qualified"] is True
    assert result["checks"]["retest_confirmed"] is True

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
    result = build_strategy("trend_pullback").analyze(candles(30), {})
    assert result["signal"] == "WAIT"
    assert result["score"] == 0

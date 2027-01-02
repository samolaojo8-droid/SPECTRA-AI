import numpy as np
import pandas as pd
import pytest

from research.market_state_engine import analyze_market_state


def candles(n=300, drift=0.03):
    close = 1.10 + np.arange(n) * drift / n
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + 0.0005
    low = np.minimum(open_, close) - 0.0005
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close})


def test_market_state_is_context_not_trade_signal():
    result = analyze_market_state(candles())
    assert result["signal_generated"] is False
    assert result["order_authorized"] is False
    assert result["research_only"] is True
    assert "trend" in result and "volatility" in result
    assert "momentum" in result and "price_action" in result
    assert result["eligible_research_families"]


def test_rejects_short_history():
    with pytest.raises(ValueError, match="250"):
        analyze_market_state(candles(200))


def test_rejects_invalid_ohlc():
    frame = candles()
    frame.loc[299, "high"] = frame.loc[299, "low"] - 0.01
    with pytest.raises(ValueError, match="Invalid OHLC"):
        analyze_market_state(frame)


def test_zero_range_latest_candle_is_classified_safely():
    frame = candles()
    frame.loc[299, ["open", "high", "low", "close"]] = 1.2
    result = analyze_market_state(frame)
    assert result["price_action"]["candle_quality"] == "unclassified"

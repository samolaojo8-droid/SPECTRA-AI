import numpy as np

from engine.seven_component_strategy import SevenComponentStrategyEngine


def candles(count=100):
    rows = []
    for i in range(count):
        close = 100 + i * 0.1 + np.sin(i / 3) * 0.3
        rows.append({
            "open": close - 0.05,
            "high": close + 0.2,
            "low": close - 0.2,
            "close": close,
        })
    return rows


def valid_indicators(rows):
    price = rows[-1]["close"]
    return {
        "price": price,
        "ema20": price - 0.2,
        "ema50": price - 0.5,
        "rsi": 58,
        "adx14": 25,
        "macd": 0.4,
        "macd_signal": 0.2,
        "bollinger_lower": price - 2,
        "bollinger_middle": price - 0.5,
        "bollinger_upper": price + 2,
    }


def test_seven_component_candidate_is_explicitly_research_only():
    rows = candles()
    result = SevenComponentStrategyEngine.analyze(rows, valid_indicators(rows))
    assert result["research_only"] is True
    assert result["production_enabled"] is False
    assert result["trading_enabled"] is False
    assert set(result["checks"]) == {
        "ema20", "ema50", "rsi14", "williams_fractals",
        "adx14", "macd", "bollinger_bands",
    }


def test_missing_new_indicator_fails_closed():
    rows = candles()
    indicators = valid_indicators(rows)
    indicators.pop("adx14")
    result = SevenComponentStrategyEngine.analyze(rows, indicators)
    assert result["signal"] == "NO TRADE"
    assert result["qualified"] is False


def test_price_mismatch_fails_closed():
    rows = candles()
    indicators = valid_indicators(rows)
    indicators["price"] += 1
    result = SevenComponentStrategyEngine.analyze(rows, indicators)
    assert result["signal"] == "NO TRADE"

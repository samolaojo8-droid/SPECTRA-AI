import numpy as np

from engine.indicators import IndicatorEngine


def make_candles(count=300):
    rows = []
    for i in range(count):
        close = 100 + 0.03 * i + 1.2 * np.sin(i / 7) + 0.4 * np.sin(i / 2.3)
        previous = rows[-1]["close"] if rows else close - 0.1
        rows.append({
            "open": previous,
            "high": max(previous, close) + 0.25,
            "low": min(previous, close) - 0.25,
            "close": close,
        })
    return rows


def test_adx_returns_aligned_series_and_valid_values():
    rows = make_candles()
    import pandas as pd
    result = IndicatorEngine.calculate_adx(pd.DataFrame(rows), 14)
    assert len(result) == len(rows)
    assert np.isfinite(result.iloc[-1])
    assert 0 <= result.iloc[-1] <= 100


def test_macd_returns_three_aligned_series():
    import pandas as pd
    close = pd.Series([100 + i * 0.1 + np.sin(i / 5) for i in range(100)])
    line, signal, histogram = IndicatorEngine.calculate_macd(close)
    assert len(line) == len(signal) == len(histogram) == len(close)
    assert np.isclose(histogram.iloc[-1], line.iloc[-1] - signal.iloc[-1])


def test_bollinger_bands_enclose_middle_band():
    import pandas as pd
    close = pd.Series([100 + np.sin(i / 4) for i in range(100)])
    lower, middle, upper = IndicatorEngine.calculate_bollinger_bands(close)
    assert lower.iloc[-1] < middle.iloc[-1] < upper.iloc[-1]


def test_analyze_extended_includes_three_additional_indicators():
    result = IndicatorEngine.analyze_extended(make_candles())
    assert {
        "adx14", "macd", "macd_signal", "macd_histogram",
        "bollinger_lower", "bollinger_middle", "bollinger_upper",
    }.issubset(result)
    assert all(np.isfinite(result[key]) for key in (
        "adx14", "macd", "macd_signal", "macd_histogram",
        "bollinger_lower", "bollinger_middle", "bollinger_upper",
    ))


def test_original_analyze_schema_remains_unchanged():
    result = IndicatorEngine.analyze(make_candles())
    assert set(result) == {
        "price", "ema20", "ema50", "rsi", "trend",
        "upper_fractal", "lower_fractal", "candles_analyzed",
    }

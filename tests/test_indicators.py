import numpy as np
import pandas as pd
import pytest

from engine.indicators import IndicatorEngine


def make_candles(count=100, trend=0.1):
    candles = []

    for i in range(count):
        close = 100 + (i * trend)

        candles.append({
            "open": close - 0.2,
            "high": close + 1,
            "low": close - 1,
            "close": close,
        })

    return candles


# VALIDATION

def test_accepts_valid_candles():
    result = IndicatorEngine.validate_candles(make_candles())

    assert len(result) == 100
    assert all(
        column in result.columns
        for column in ["open", "high", "low", "close"]
    )


def test_accepts_valid_dataframe_input():
    dataframe = pd.DataFrame(make_candles())

    result = IndicatorEngine.validate_candles(dataframe)

    assert len(result) == 100
    assert result.equals(dataframe.reset_index(drop=True))


def test_rejects_empty_dataframe():
    with pytest.raises(ValueError, match="At least 60"):
        IndicatorEngine.validate_candles(pd.DataFrame())


def test_rejects_dataframe_with_insufficient_candles():
    with pytest.raises(ValueError, match="At least 60"):
        IndicatorEngine.validate_candles(pd.DataFrame(make_candles(59)))


def test_rejects_none_candles():
    with pytest.raises(ValueError, match="At least 60"):
        IndicatorEngine.validate_candles(None)


def test_rejects_insufficient_candles():
    with pytest.raises(ValueError, match="At least 60"):
        IndicatorEngine.validate_candles(make_candles(59))


def test_accepts_exactly_60_candles():
    result = IndicatorEngine.validate_candles(make_candles(60))

    assert len(result) == 60


def test_rejects_empty_candles():
    with pytest.raises(ValueError):
        IndicatorEngine.validate_candles([])


def test_rejects_missing_columns():
    candles = make_candles()

    for candle in candles:
        candle.pop("high")

    with pytest.raises(ValueError, match="Invalid candle structure"):
        IndicatorEngine.validate_candles(candles)


def test_rejects_invalid_prices():
    candles = make_candles()
    candles[0]["close"] = "invalid"

    with pytest.raises(ValueError, match="Invalid candle prices"):
        IndicatorEngine.validate_candles(candles)


def test_rejects_nan_prices():
    candles = make_candles()
    candles[0]["close"] = np.nan

    with pytest.raises(ValueError, match="Invalid candle prices"):
        IndicatorEngine.validate_candles(candles)


def test_rejects_infinite_prices():
    candles = make_candles()
    candles[0]["close"] = np.inf

    with pytest.raises(ValueError, match="Non-finite"):
        IndicatorEngine.validate_candles(candles)


def test_rejects_invalid_high_low_relationship():
    candles = make_candles()
    candles[0]["high"] = 90

    with pytest.raises(ValueError, match="Invalid high/low"):
        IndicatorEngine.validate_candles(candles)


def test_rejects_high_below_close():
    candles = make_candles()
    candles[0]["high"] = candles[0]["close"] - 1

    with pytest.raises(ValueError, match="High is below"):
        IndicatorEngine.validate_candles(candles)


def test_rejects_low_above_close():
    candles = make_candles()
    candles[0]["low"] = candles[0]["close"] + 1

    with pytest.raises(ValueError, match="Low is above"):
        IndicatorEngine.validate_candles(candles)


# EMA

def test_calculates_ema():
    series = pd.Series([10, 20, 30, 40, 50])

    result = IndicatorEngine.calculate_ema(series, 3)

    assert len(result) == len(series)
    assert result.notna().all()


def test_ema_follows_price_direction():
    series = pd.Series(range(1, 101), dtype=float)

    result = IndicatorEngine.calculate_ema(series, 20)

    assert result.iloc[-1] > result.iloc[0]


def test_ema_responds_to_period():
    series = pd.Series(range(1, 101), dtype=float)

    fast = IndicatorEngine.calculate_ema(series, 20)
    slow = IndicatorEngine.calculate_ema(series, 50)

    assert fast.iloc[-1] > slow.iloc[-1]


def test_ema_of_constant_prices_remains_constant():
    series = pd.Series([100.0] * 100)

    result = IndicatorEngine.calculate_ema(series, 20)

    assert np.allclose(result, 100.0)


# RSI

def test_rsi_returns_values():
    series = pd.Series(
        np.linspace(100, 150, 100)
    )

    result = IndicatorEngine.calculate_rsi(series)

    assert len(result) == len(series)
    assert result.notna().any()


def test_rsi_stays_within_valid_range():
    series = pd.Series(
        100 + np.sin(np.arange(100)) * 5
    )

    result = IndicatorEngine.calculate_rsi(series).dropna()

    assert (result >= 0).all()
    assert (result <= 100).all()


def test_rsi_is_100_during_continuous_gains():
    series = pd.Series(
        np.arange(100, 200, dtype=float)
    )

    result = IndicatorEngine.calculate_rsi(series)

    assert result.iloc[-1] == 100


def test_rsi_is_zero_during_continuous_losses():
    series = pd.Series(
        np.arange(200, 100, -1, dtype=float)
    )

    result = IndicatorEngine.calculate_rsi(series)

    assert result.iloc[-1] == 0


def test_rsi_is_50_during_flat_market():
    series = pd.Series([100.0] * 100)

    result = IndicatorEngine.calculate_rsi(series)

    assert result.iloc[-1] == 50


def test_rsi_custom_period():
    series = pd.Series(
        np.linspace(100, 150, 100)
    )

    result = IndicatorEngine.calculate_rsi(
        series,
        period=7,
    )

    assert result.notna().any()


# WILLIAMS FRACTALS

def make_fractal_candles(count=65):
    candles = make_candles(count)

    # Create an upper fractal at index 30.
    candles[30]["high"] = 120

    # Create a lower fractal at index 40.
    candles[40]["low"] = 80

    return pd.DataFrame(candles)


def test_detects_upper_fractal():
    df = make_fractal_candles()

    upper, lower = IndicatorEngine.calculate_fractals(df)

    assert upper.iloc[30]


def test_detects_lower_fractal():
    df = make_fractal_candles()

    upper, lower = IndicatorEngine.calculate_fractals(df)

    assert lower.iloc[40]


def test_does_not_detect_upper_fractal_without_lower_neighbors():
    candles = make_candles()

    candles[30]["high"] = 110
    candles[29]["high"] = 110

    df = pd.DataFrame(candles)

    upper, lower = IndicatorEngine.calculate_fractals(df)

    assert not upper.iloc[30]


def test_does_not_detect_lower_fractal_without_higher_neighbors():
    candles = make_candles()

    candles[30]["low"] = 90
    candles[29]["low"] = 90

    df = pd.DataFrame(candles)

    upper, lower = IndicatorEngine.calculate_fractals(df)

    assert not lower.iloc[30]


def test_fractal_confirmation_requires_two_right_candles():
    candles = make_candles(65)

    # Index 63 has only one candle after it.
    candles[63]["high"] = 120

    df = pd.DataFrame(candles)

    upper, lower = IndicatorEngine.calculate_fractals(df)

    assert upper.iloc[63]

    # Analyze must exclude this unconfirmed fractal.
    result = IndicatorEngine.analyze(candles)

    assert result["upper_fractal"] is None


def test_analyze_includes_confirmed_fractal():
    candles = make_candles(65)

    # Index 62 has two candles after it.
    candles[62]["high"] = 120

    result = IndicatorEngine.analyze(candles)

    assert result["upper_fractal"] == 120


# COMPLETE ANALYSIS

def test_analyze_returns_expected_fields():
    result = IndicatorEngine.analyze(make_candles())

    expected = {
        "price",
        "ema20",
        "ema50",
        "rsi",
        "trend",
        "upper_fractal",
        "lower_fractal",
        "candles_analyzed",
    }

    assert set(result.keys()) == expected


def test_analyze_returns_numeric_indicators():
    result = IndicatorEngine.analyze(make_candles())

    assert isinstance(result["price"], float)
    assert isinstance(result["ema20"], float)
    assert isinstance(result["ema50"], float)
    assert isinstance(result["rsi"], float)


def test_analyze_detects_bullish_trend():
    result = IndicatorEngine.analyze(
        make_candles(100, trend=0.5)
    )

    assert result["trend"] == "BULLISH"


def test_analyze_detects_bearish_trend():
    candles = make_candles(100, trend=-0.5)

    result = IndicatorEngine.analyze(candles)

    assert result["trend"] == "BEARISH"


def test_analyze_detects_neutral_trend():
    candles = make_candles(100, trend=0)

    result = IndicatorEngine.analyze(candles)

    assert result["trend"] == "NEUTRAL"


def test_analyze_reports_correct_candle_count():
    candles = make_candles(120)

    result = IndicatorEngine.analyze(candles)

    assert result["candles_analyzed"] == 120


def test_analyze_price_matches_latest_close():
    candles = make_candles(100)

    result = IndicatorEngine.analyze(candles)

    assert result["price"] == candles[-1]["close"]


def test_analyze_rejects_insufficient_history():
    with pytest.raises(ValueError, match="At least 60"):
        IndicatorEngine.analyze(make_candles(50))


def test_analyze_accepts_dataframe_input():
    dataframe = pd.DataFrame(make_candles())

    result = IndicatorEngine.analyze(dataframe)

    assert result["candles_analyzed"] == 100

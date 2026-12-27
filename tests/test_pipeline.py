import numpy as np
import pandas as pd
import pytest

from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine
from engine.expiration import ExpirationEngine
from engine.backtester import Backtester


def make_market_data(count=300):
    """Generate synthetic, continuous OHLC market data."""

    start = 1767268800
    candles = []

    for i in range(count):
        close = (
            100
            + (i * 0.035)
            + 2.5 * np.sin(i / 5)
            + 0.8 * np.sin(i / 2)
        )

        open_price = close - 0.15 * np.cos(i)

        candles.append({
            "time": start + i * 60,
            "open": open_price,
            "high": max(open_price, close) + 0.5,
            "low": min(open_price, close) - 0.5,
            "close": close,
        })

    return candles


@pytest.fixture
def market_data():
    return make_market_data()


# INDICATOR -> STRATEGY

def test_indicators_feed_strategy(market_data):
    indicator_engine = IndicatorEngine()
    strategy_engine = StrategyEngine()

    history = market_data[:100]

    candle_data = [
        {
            "open": c["open"],
            "high": c["high"],
            "low": c["low"],
            "close": c["close"],
        }
        for c in history
    ]

    indicators = indicator_engine.analyze(candle_data)

    decision = strategy_engine.analyze(
        candle_data,
        indicators,
    )

    assert indicators["ema20"] > 0
    assert indicators["ema50"] > 0
    assert 0 <= indicators["rsi"] <= 100

    assert decision["signal"] in (
        "BUY", "SELL", "WAIT"
    )

    assert 0 <= decision["score"] <= 100


def test_strategy_receives_current_indicator_price(market_data):
    history = market_data[:100]

    candle_data = [
        {
            key: candle[key]
            for key in ("open", "high", "low", "close")
        }
        for candle in history
    ]

    indicators = IndicatorEngine.analyze(candle_data)

    assert indicators["price"] == candle_data[-1]["close"]


# EXPIRATION ENGINE

def test_expiration_engine_integrates_with_indicator_data(market_data):
    engine = ExpirationEngine()

    df = pd.DataFrame(market_data)

    df["timestamp"] = pd.to_datetime(
        df["time"],
        unit="s",
        utc=True,
    )

    result = engine.evaluate(
        candles=df,
        signal="BUY",
        signal_time=pd.to_datetime(
            market_data[100]["time"],
            unit="s",
            utc=True,
        ),
        expiration="1m",
        candle_seconds=60,
    )

    assert result.status == "EVALUATED"
    assert result.entry_price is not None
    assert result.exit_price is not None


# COMPLETE BACKTEST

def test_backtester_runs_complete_pipeline(market_data):
    backtester = Backtester()

    result = backtester.run(
        candles=market_data,
        symbol="EURUSD",
        market="NORMAL",
        timeframe_seconds=60,
    )

    assert result["symbol"] == "EURUSD"
    assert result["market"] == "NORMAL"
    assert result["candles_tested"] == 300

    assert isinstance(result["signals_generated"], int)
    assert isinstance(result["results"], list)
    assert isinstance(result["statistics"], dict)


def test_backtest_statistics_match_records(market_data):
    backtester = Backtester()

    result = backtester.run(
        market_data,
        "EURUSD",
        "NORMAL",
    )

    assert result["statistics"]["total"] == len(
        result["results"]
    )


def test_backtest_records_have_valid_signals(market_data):
    backtester = Backtester()

    result = backtester.run(
        market_data,
        "EURUSD",
        "NORMAL",
    )

    for record in result["results"]:
        assert record["signal"] in ("BUY", "SELL")
        assert 0 <= record["score"] <= 100


def test_backtest_has_no_invalid_expiration_names(market_data):
    backtester = Backtester()

    result = backtester.run(
        market_data,
        "EURUSD",
        "NORMAL",
    )

    allowed = {"30s", "1m", "2m", "3m", "5m"}

    for record in result["results"]:
        assert record["expiration"] in allowed


def test_backtest_does_not_claim_profitability_without_results():
    statistics = Backtester.statistics([])

    assert statistics["total"] == 0
    assert statistics["expirations"] == {}
    assert statistics["message"] == (
        "No qualifying signals found."
    )


# RESEARCH DATA INTEGRITY

def test_backtest_preserves_market_identity(market_data):
    backtester = Backtester()

    result = backtester.run(
        market_data,
        "XAUUSD",
        "OTC",
    )

    for record in result["results"]:
        assert record["symbol"] == "XAUUSD"
        assert record["market"] == "OTC"


def test_backtest_signal_count_matches_unique_signals(market_data):
    backtester = Backtester()

    result = backtester.run(
        market_data,
        "EURUSD",
        "NORMAL",
    )

    unique_signals = {
        (record["signal_time"], record["signal"])
        for record in result["results"]
    }

    assert result["signals_generated"] == len(unique_signals)
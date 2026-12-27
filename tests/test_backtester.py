import numpy as np
import pandas as pd
import pytest

from engine.backtester import Backtester


def make_candles(count=120):
    """Generate valid, evenly spaced historical candles."""

    timestamps = np.arange(
        1767268800,
        1767268800 + count * 60,
        60,
    )

    data = []

    for i, timestamp in enumerate(timestamps):
        price = 100 + (i * 0.1)

        data.append({
            "time": timestamp,
            "open": price,
            "high": price + 1,
            "low": price - 1,
            "close": price + 0.5,
        })

    return data


class FakeIndicators:
    """Controlled indicator engine for isolated backtester tests."""

    def __init__(self):
        self.history_lengths = []

    def analyze(self, candles):
        self.history_lengths.append(len(candles))

        return {
            "ema20": 110,
            "ema50": 100,
            "rsi": 60,
            "price": candles[-1]["close"],
        }


class FakeStrategy:
    """Controlled strategy engine for isolated backtester tests."""

    def __init__(self, signal="BUY", score=90):
        self.signal = signal
        self.score = score
        self.history_lengths = []

    def analyze(self, candles, indicators):
        self.history_lengths.append(len(candles))

        return {
            "signal": self.signal,
            "score": self.score,
            "qualified": self.signal in ("BUY", "SELL"),
            "reasons": [],
        }


class FakeExpiration:
    """Controlled expiration engine for isolated backtester tests."""

    def evaluate_all(
        self,
        candles,
        signal,
        signal_time,
        candle_seconds=60,
    ):
        return [
            {
                "expiration": "30s",
                "result": "WIN",
                "entry_price": 100,
                "exit_price": 101,
                "status": "EVALUATED",
            },
            {
                "expiration": "1m",
                "result": "LOSS",
                "entry_price": 100,
                "exit_price": 99,
                "status": "EVALUATED",
            },
            {
                "expiration": "2m",
                "result": "PUSH",
                "entry_price": 100,
                "exit_price": 100,
                "status": "EVALUATED",
            },
            {
                "expiration": "3m",
                "result": None,
                "entry_price": 100,
                "exit_price": None,
                "status": "UNAVAILABLE",
            },
            {
                "expiration": "5m",
                "result": "WIN",
                "entry_price": 100,
                "exit_price": 102,
                "status": "EVALUATED",
            },
        ]


@pytest.fixture
def backtester():
    tester = Backtester()

    tester.indicators = FakeIndicators()
    tester.strategy = FakeStrategy()
    tester.expiration = FakeExpiration()

    return tester


# INITIALIZATION

def test_default_initialization():
    tester = Backtester()

    assert tester.minimum_history == 60
    assert tester.minimum_score == 80


def test_custom_initialization():
    tester = Backtester(
        minimum_history=70,
        minimum_score=85,
    )

    assert tester.minimum_history == 70
    assert tester.minimum_score == 85


# HISTORICAL DATA VALIDATION

def test_prepare_valid_data():
    result = Backtester.prepare_data(make_candles())

    assert len(result) == 120
    assert "time" in result.columns
    assert "open" in result.columns
    assert "high" in result.columns
    assert "low" in result.columns
    assert "close" in result.columns


def test_rejects_missing_columns():
    candles = make_candles()

    for candle in candles:
        candle.pop("high")

    with pytest.raises(ValueError, match="Missing candle columns"):
        Backtester.prepare_data(candles)


def test_rejects_invalid_numeric_data():
    candles = make_candles()
    candles[0]["close"] = "invalid"

    with pytest.raises(ValueError, match="Invalid historical data"):
        Backtester.prepare_data(candles)


def test_rejects_nan_values():
    candles = make_candles()
    candles[0]["open"] = np.nan

    with pytest.raises(ValueError, match="Invalid historical data"):
        Backtester.prepare_data(candles)


def test_rejects_infinite_values():
    candles = make_candles()
    candles[0]["close"] = np.inf

    with pytest.raises(ValueError, match="Non-finite"):
        Backtester.prepare_data(candles)


def test_rejects_fewer_than_100_candles():
    candles = make_candles(99)

    with pytest.raises(ValueError, match="At least 100"):
        Backtester.prepare_data(candles)


def test_accepts_exactly_100_candles():
    candles = make_candles(100)

    result = Backtester.prepare_data(candles)

    assert len(result) == 100


def test_sorts_historical_data():
    candles = make_candles()
    candles.reverse()

    result = Backtester.prepare_data(candles)

    assert result["time"].is_monotonic_increasing


def test_removes_duplicate_timestamps():
    candles = make_candles()

    duplicate = candles[0].copy()
    duplicate["close"] = 105

    candles.append(duplicate)

    result = Backtester.prepare_data(candles)

    assert not result["time"].duplicated().any()
    assert len(result) == 119


def test_rejects_invalid_high_low_relationship():
    candles = make_candles()
    candles[0]["high"] = 50

    with pytest.raises(ValueError, match="Invalid OHLC"):
        Backtester.prepare_data(candles)


def test_rejects_invalid_low_price():
    candles = make_candles()
    candles[0]["low"] = 110

    with pytest.raises(ValueError, match="Invalid OHLC"):
        Backtester.prepare_data(candles)


# TIMEFRAME VALIDATION

def test_rejects_zero_timeframe(backtester):
    with pytest.raises(ValueError, match="Invalid timeframe"):
        backtester.run(
            make_candles(),
            "EURUSD",
            "NORMAL",
            timeframe_seconds=0,
        )


def test_rejects_negative_timeframe(backtester):
    with pytest.raises(ValueError, match="Invalid timeframe"):
        backtester.run(
            make_candles(),
            "EURUSD",
            "NORMAL",
            timeframe_seconds=-60,
        )


def test_rejects_missing_candles(backtester):
    candles = make_candles()

    del candles[10]

    with pytest.raises(ValueError, match="missing or irregular"):
        backtester.run(
            candles,
            "EURUSD",
            "NORMAL",
        )


def test_rejects_irregular_candle_intervals(backtester):
    candles = make_candles()

    candles[10]["time"] += 30

    with pytest.raises(ValueError, match="missing or irregular"):
        backtester.run(
            candles,
            "EURUSD",
            "NORMAL",
        )


# SIGNAL GENERATION

def test_generates_buy_signals(backtester):
    result = backtester.run(
        make_candles(),
        "EURUSD",
        "NORMAL",
    )

    assert result["signals_generated"] > 0

    assert all(
        record["signal"] == "BUY"
        for record in result["results"]
    )


def test_generates_sell_signals(backtester):
    backtester.strategy = FakeStrategy(
        signal="SELL",
        score=90,
    )

    result = backtester.run(
        make_candles(),
        "GBPUSD",
        "OTC",
    )

    assert result["signals_generated"] > 0

    assert all(
        record["signal"] == "SELL"
        for record in result["results"]
    )


def test_rejects_signals_below_minimum_score(backtester):
    backtester.strategy = FakeStrategy(
        signal="BUY",
        score=70,
    )

    result = backtester.run(
        make_candles(),
        "EURUSD",
        "NORMAL",
    )

    assert result["signals_generated"] == 0
    assert result["results"] == []


def test_rejects_wait_signals(backtester):
    backtester.strategy = FakeStrategy(
        signal="WAIT",
        score=95,
    )

    result = backtester.run(
        make_candles(),
        "EURUSD",
        "NORMAL",
    )

    assert result["signals_generated"] == 0


def test_returns_symbol_and_market(backtester):
    result = backtester.run(
        make_candles(),
        "XAUUSD",
        "OTC",
    )

    assert result["symbol"] == "XAUUSD"
    assert result["market"] == "OTC"


def test_returns_correct_candle_count(backtester):
    result = backtester.run(
        make_candles(120),
        "EURUSD",
        "NORMAL",
    )

    assert result["candles_tested"] == 120


# LOOK-AHEAD BIAS

def test_indicator_engine_never_receives_future_candles(backtester):
    candles = make_candles(120)

    backtester.run(
        candles,
        "EURUSD",
        "NORMAL",
    )

    history_lengths = backtester.indicators.history_lengths

    assert history_lengths

    assert all(
        length < 120
        for length in history_lengths
    )


def test_strategy_receives_only_available_history(backtester):
    candles = make_candles(120)

    backtester.run(
        candles,
        "EURUSD",
        "NORMAL",
    )

    history_lengths = backtester.strategy.history_lengths

    assert history_lengths

    assert all(
        length < 120
        for length in history_lengths
    )


def test_historical_history_grows_one_candle_at_a_time(backtester):
    candles = make_candles(120)

    backtester.run(
        candles,
        "EURUSD",
        "NORMAL",
    )

    lengths = backtester.indicators.history_lengths

    assert lengths == sorted(lengths)

    assert all(
        lengths[i + 1] - lengths[i] == 1
        for i in range(len(lengths) - 1)
    )


# EXPIRATION RESULTS

def test_generates_five_expiration_results(backtester):
    result = backtester.run(
        make_candles(),
        "EURUSD",
        "NORMAL",
    )

    assert len(result["results"]) == (
        result["signals_generated"] * 5
    )


def test_records_contain_required_fields(backtester):
    result = backtester.run(
        make_candles(),
        "EURUSD",
        "NORMAL",
    )

    expected = {
        "symbol",
        "market",
        "signal",
        "score",
        "signal_time",
        "expiration",
        "result",
        "entry_price",
        "exit_price",
        "status",
    }

    for record in result["results"]:
        assert set(record.keys()) == expected


def test_expiration_engine_receives_next_candle_time(backtester):
    candles = make_candles()

    result = backtester.run(
        candles,
        "EURUSD",
        "NORMAL",
    )

    first_signal = result["results"][0]

    expected_time = candles[61]["time"]

    assert first_signal["signal_time"] == expected_time


# STATISTICS

def test_statistics_counts_results():
    records = [
        {
            "expiration": "1m",
            "result": "WIN",
            "status": "EVALUATED",
        },
        {
            "expiration": "1m",
            "result": "LOSS",
            "status": "EVALUATED",
        },
        {
            "expiration": "1m",
            "result": "PUSH",
            "status": "EVALUATED",
        },
        {
            "expiration": "1m",
            "result": None,
            "status": "UNAVAILABLE",
        },
    ]

    result = Backtester.statistics(records)

    stats = result["expirations"]["1m"]

    assert result["total"] == 4
    assert stats["wins"] == 1
    assert stats["losses"] == 1
    assert stats["pushes"] == 1
    assert stats["unavailable"] == 1
    assert stats["evaluated"] == 3
    assert stats["win_rate"] == 50.0


def test_statistics_separate_expirations():
    records = [
        {
            "expiration": "1m",
            "result": "WIN",
            "status": "EVALUATED",
        },
        {
            "expiration": "2m",
            "result": "LOSS",
            "status": "EVALUATED",
        },
    ]

    result = Backtester.statistics(records)

    assert "1m" in result["expirations"]
    assert "2m" in result["expirations"]


def test_statistics_excludes_pushes_from_win_rate():
    records = [
        {
            "expiration": "1m",
            "result": "WIN",
            "status": "EVALUATED",
        },
        {
            "expiration": "1m",
            "result": "PUSH",
            "status": "EVALUATED",
        },
        {
            "expiration": "1m",
            "result": "PUSH",
            "status": "EVALUATED",
        },
    ]

    result = Backtester.statistics(records)

    assert result["expirations"]["1m"]["win_rate"] == 100.0


def test_statistics_handles_no_records():
    result = Backtester.statistics([])

    assert result["total"] == 0
    assert result["expirations"] == {}
    assert "No qualifying signals" in result["message"]


def test_statistics_handles_only_unavailable_results():
    records = [
        {
            "expiration": "1m",
            "result": None,
            "status": "UNAVAILABLE",
        },
    ]

    result = Backtester.statistics(records)

    stats = result["expirations"]["1m"]

    assert stats["unavailable"] == 1
    assert stats["win_rate"] is None
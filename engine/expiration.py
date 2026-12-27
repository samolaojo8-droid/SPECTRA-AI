import pandas as pd
import pytest

from engine.expiration import (
    ExpirationEngine,
    ExpirationResult,
    EXPIRATION_SECONDS,
)


@pytest.fixture
def engine():
    return ExpirationEngine()


def make_candles(count=10, start="2026-01-01 10:00:00"):
    timestamps = pd.date_range(
        start=start,
        periods=count,
        freq="1min",
        tz="UTC",
    )

    data = []

    for i, timestamp in enumerate(timestamps):
        data.append({
            "timestamp": timestamp,
            "open": 100.0 + i,
            "high": 103.0 + i,
            "low": 99.0 + i,
            "close": 102.0 + i,
        })

    return pd.DataFrame(data)


SIGNAL_TIME = "2026-01-01 10:00:00+00:00"


# EXPIRATION CONFIGURATION

def test_supported_expirations(engine):
    assert engine.expirations == {
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
    }


def test_expiration_constants():
    assert EXPIRATION_SECONDS["30s"] == 30
    assert EXPIRATION_SECONDS["1m"] == 60
    assert EXPIRATION_SECONDS["5m"] == 300


# INPUT VALIDATION

def test_rejects_non_dataframe(engine):
    with pytest.raises(TypeError):
        engine.evaluate(
            [],
            "BUY",
            SIGNAL_TIME,
            "1m",
        )


def test_rejects_missing_columns(engine):
    candles = pd.DataFrame({
        "timestamp": [SIGNAL_TIME],
        "open": [100],
        "close": [101],
    })

    with pytest.raises(ValueError, match="Missing candle columns"):
        engine.evaluate(
            candles,
            "BUY",
            SIGNAL_TIME,
            "1m",
        )


def test_rejects_invalid_signal(engine):
    candles = make_candles()

    with pytest.raises(ValueError, match="Signal must be"):
        engine.evaluate(
            candles,
            "HOLD",
            SIGNAL_TIME,
            "1m",
        )


def test_rejects_unsupported_expiration(engine):
    candles = make_candles()

    with pytest.raises(ValueError, match="Unsupported expiration"):
        engine.evaluate(
            candles,
            "BUY",
            SIGNAL_TIME,
            "10m",
        )


def test_rejects_nonpositive_candle_seconds(engine):
    candles = make_candles()

    with pytest.raises(ValueError, match="candle_seconds"):
        engine.evaluate(
            candles,
            "BUY",
            SIGNAL_TIME,
            "1m",
            candle_seconds=0,
        )


def test_rejects_invalid_signal_timestamp(engine):
    candles = make_candles()

    with pytest.raises(ValueError, match="Invalid signal timestamp"):
        engine.evaluate(
            candles,
            "BUY",
            "not-a-date",
            "1m",
        )


# CANDLE VALIDATION

def test_rejects_nonpositive_prices(engine):
    candles = make_candles()
    candles.loc[0, "open"] = 0

    with pytest.raises(ValueError, match="greater than zero"):
        engine.evaluate(
            candles,
            "BUY",
            SIGNAL_TIME,
            "1m",
        )


def test_rejects_invalid_ohlc(engine):
    candles = make_candles()
    candles.loc[0, "high"] = 90

    with pytest.raises(ValueError, match="Invalid OHLC"):
        engine.evaluate(
            candles,
            "BUY",
            SIGNAL_TIME,
            "1m",
        )


def test_sorts_candles_by_timestamp(engine):
    candles = make_candles()
    shuffled = candles.iloc[::-1].reset_index(drop=True)

    prepared = engine._prepare_candles(shuffled)

    assert prepared["timestamp"].is_monotonic_increasing


def test_removes_duplicate_timestamps(engine):
    candles = make_candles()

    duplicate = candles.iloc[[0]].copy()
    duplicate["open"] = 110
    duplicate["high"] = 112
    duplicate["low"] = 109
    duplicate["close"] = 111

    candles = pd.concat(
        [candles, duplicate],
        ignore_index=True,
    )

    prepared = engine._prepare_candles(candles)

    assert not prepared["timestamp"].duplicated().any()
    assert prepared.iloc[0]["open"] == 110


def test_drops_invalid_rows(engine):
    candles = make_candles
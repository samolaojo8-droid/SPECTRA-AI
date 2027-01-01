import math

import pytest

from scripts.trend_pullback_backtest import (
    calculate_signals, classify, evaluate_history, validate_history,
)


def make_history(count=150):
    rows = []
    for i in range(count):
        close = 100 + i * 0.03 + math.sin(i * 0.31) * 0.35
        rows.append({
            "timestamp": 1_700_000_040 + i * 60,
            "open": close - 0.02,
            "high": close + 0.15,
            "low": close - 0.15,
            "close": close,
        })
    return {"symbol": "TEST_otc", "market": "OTC", "timeframe": "1m", "candles": rows}


def test_accepts_provider_timestamp_and_normalizes():
    rows = validate_history(make_history())
    assert len(rows) == 150
    assert "time" in rows[0]


def test_rejects_gaps():
    payload = make_history()
    payload["candles"].pop(80)
    with pytest.raises(ValueError, match="Gapped"):
        validate_history(payload)


def test_rejects_bad_ohlc():
    payload = make_history()
    payload["candles"][10]["high"] = 1
    with pytest.raises(ValueError, match="high"):
        validate_history(payload)


def test_outcome_classification():
    assert classify("BUY", 10, 11) == "WIN"
    assert classify("BUY", 10, 9) == "LOSS"
    assert classify("SELL", 10, 9) == "WIN"
    assert classify("SELL", 10, 10) == "PUSH"


def test_expiration_reports_are_research_only_and_include_three_minutes():
    report = evaluate_history(make_history())
    assert set(report["expiration_results"]) == {"60", "120", "180"}
    assert set(report["paired_expiration_results"]) == {"60", "120", "180"}
    assert report["same_signal_timestamps_for_paired_results"] is True
    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False
    for seconds in ("60", "120", "180"):
        summary = report["paired_expiration_results"][seconds]
        assert summary["wins"] + summary["losses"] + summary["pushes"] == summary["signals"]


def test_signal_confirmation_never_uses_unclosed_future_candles():
    payload = make_history(150)
    signals = calculate_signals(validate_history(payload))
    for signal in signals:
        assert signal["fractal_confirmed_at"] == signal["signal_time"]
        assert signal["pullback_index"] == signal["signal_index"] - 2



def test_engineered_confirmed_fractal_signal_is_non_vacuous_and_uses_closed_bars():
    import numpy as np

    # Deterministically generate a reproducible OHLC path that contains a
    # valid fixed-rule candidate. This tests the actual signal path, not just
    # the metadata emitted by an empty signal list.
    np.random.seed(42)
    selected = None
    for _ in range(14):
        drift = np.random.choice([0.005, -0.005, 0.0])
        steps = np.random.normal(drift, 0.08, 150)
        closes = 100 + np.cumsum(steps)
        opens = np.r_[closes[0], closes[:-1]]
        highs = np.maximum(opens, closes) + np.random.uniform(0.01, 0.12, 150)
        lows = np.minimum(opens, closes) - np.random.uniform(0.01, 0.12, 150)
        rows = [
            {
                "timestamp": 1_700_000_040 + i * 60,
                "open": float(opens[i]),
                "high": float(highs[i]),
                "low": float(lows[i]),
                "close": float(closes[i]),
            }
            for i in range(150)
        ]
        payload = {
            "symbol": "ENGINEERED_otc",
            "market": "OTC",
            "timeframe": "1m",
            "candles": rows,
        }
        signals = calculate_signals(validate_history(payload))
        if signals:
            selected = (rows, signals)
            break

    assert selected is not None, "The deterministic fixture must produce a candidate."
    rows, signals = selected
    signal = signals[0]
    i = signal["signal_index"]
    j = signal["pullback_index"]
    assert signal["fractal_confirmed_at"] == rows[i]["timestamp"]
    assert j == i - 2

    # The fractal is confirmed by the pullback candle's two completed right
    # neighbours, with the signal candle itself being the second right bar.
    if signal["direction"] == "BUY":
        assert rows[j]["low"] < rows[j - 2]["low"]
        assert rows[j]["low"] < rows[j - 1]["low"]
        assert rows[j]["low"] < rows[j + 1]["low"]
        assert rows[j]["low"] < rows[j + 2]["low"]
    else:
        assert rows[j]["high"] > rows[j - 2]["high"]
        assert rows[j]["high"] > rows[j - 1]["high"]
        assert rows[j]["high"] > rows[j + 1]["high"]
        assert rows[j]["high"] > rows[j + 2]["high"]

    # Mutating candles strictly after the signal candle must not change
    # whether that already-confirmed signal exists or its direction.
    mutated = [dict(row) for row in rows]
    for k in range(i + 1, len(mutated)):
        mutated[k]["open"] *= 1.5
        mutated[k]["high"] *= 1.5
        mutated[k]["low"] *= 1.5
        mutated[k]["close"] *= 1.5
    original_at_i = [s for s in signals if s["signal_index"] == i]
    mutated_signals = calculate_signals(validate_history({
        **payload, "candles": mutated
    }))
    mutated_at_i = [s for s in mutated_signals if s["signal_index"] == i]
    assert [(s["direction"], s["pullback_index"]) for s in mutated_at_i] == [
        (s["direction"], s["pullback_index"]) for s in original_at_i
    ]

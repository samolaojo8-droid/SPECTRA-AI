import numpy as np
import pandas as pd

from scripts import bollinger_rsi_reversion_backtest as experiment


def make_rows(count=420):
    rows = []
    for i in range(count):
        close = 100.0 + np.sin(i * 0.17) * 0.5 + i * 0.0005
        rows.append({
            "time": 1_700_000_040 + i * 60,
            "open": close - 0.01,
            "high": close + 0.10,
            "low": close - 0.10,
            "close": close,
        })
    return rows


def test_classify_direction_and_push():
    assert experiment.classify("BUY", 10, 11) == "WIN"
    assert experiment.classify("BUY", 10, 9) == "LOSS"
    assert experiment.classify("SELL", 10, 9) == "WIN"
    assert experiment.classify("SELL", 10, 10) == "PUSH"


def test_mean_reversion_signal_requires_band_reentry_rsi_recovery_and_low_adx(monkeypatch):
    rows = make_rows(120)
    close = pd.Series([r["close"] for r in rows], dtype=float)
    lower = pd.Series([80.0] * len(rows))
    upper = pd.Series([120.0] * len(rows))
    rsi = pd.Series([50.0] * len(rows))
    adx = pd.Series([20.0] * len(rows))
    rows[99]["close"] = 79.0
    rows[100]["close"] = 81.0
    close.iloc[99] = 79.0
    close.iloc[100] = 81.0
    lower.iloc[99] = 80.0
    lower.iloc[100] = 80.0
    rsi.iloc[99] = 35.0
    rsi.iloc[100] = 38.0

    monkeypatch.setattr(
        experiment.IndicatorEngine, "calculate_bollinger_bands",
        staticmethod(lambda series, period, deviations: (lower, pd.Series([100.0] * len(rows)), upper)),
    )
    monkeypatch.setattr(
        experiment.IndicatorEngine, "calculate_rsi",
        staticmethod(lambda series, period: rsi),
    )
    monkeypatch.setattr(
        experiment.IndicatorEngine, "calculate_adx",
        staticmethod(lambda frame, period: adx),
    )

    signals = experiment.calculate_signals(rows)
    assert any(s["signal_index"] == 100 and s["direction"] == "BUY" for s in signals)


def test_future_candle_changes_do_not_rewrite_prior_signal(monkeypatch):
    rows = make_rows(120)
    lower = pd.Series([80.0] * len(rows))
    upper = pd.Series([120.0] * len(rows))
    rsi = pd.Series([50.0] * len(rows))
    adx = pd.Series([20.0] * len(rows))
    rows[99]["close"] = 79.0
    rows[100]["close"] = 81.0
    lower.iloc[99:101] = 80.0
    rsi.iloc[99] = 35.0
    rsi.iloc[100] = 38.0

    monkeypatch.setattr(
        experiment.IndicatorEngine, "calculate_bollinger_bands",
        staticmethod(lambda series, period, deviations: (lower, pd.Series([100.0] * len(rows)), upper)),
    )
    monkeypatch.setattr(experiment.IndicatorEngine, "calculate_rsi", staticmethod(lambda series, period: rsi))
    monkeypatch.setattr(experiment.IndicatorEngine, "calculate_adx", staticmethod(lambda frame, period: adx))
    before = [s for s in experiment.calculate_signals(rows) if s["signal_index"] == 100]
    assert before, "Fixture must produce a real signal."

    changed = [dict(row) for row in rows]
    for row in changed[101:]:
        row["open"] += 1000
        row["high"] += 1000
        row["low"] += 1000
        row["close"] += 1000
    after = [s for s in experiment.calculate_signals(changed) if s["signal_index"] == 100]
    assert [(s["direction"], s["signal_time"]) for s in before] == [
        (s["direction"], s["signal_time"]) for s in after
    ]


def test_periods_keep_signals_and_expiries_inside_their_boundaries():
    rows = make_rows(420)
    signals = [
        {"signal_index": 290, "signal_time": rows[290]["time"], "direction": "BUY"},
        {"signal_index": 294, "signal_time": rows[294]["time"], "direction": "BUY"},
        {"signal_index": 300, "signal_time": rows[300]["time"], "direction": "SELL"},
        {"signal_index": 416, "signal_time": rows[416]["time"], "direction": "SELL"},
    ]
    development = experiment.evaluate_period(rows, signals, 100, 294)
    holdout = experiment.evaluate_period(rows, signals, 294, len(rows))
    assert development["paired_signal_count"] == 1
    assert holdout["paired_signal_count"] == 3
    assert holdout["first_signal_timestamp"] == rows[294]["time"]


def test_history_depth_gate_rejects_shorter_old_dataset():
    rows = make_rows(420)
    payload = {"timeframe": "1m", "symbol": "TEST", "market": "OTC", "candles": rows}
    try:
        experiment.evaluate_asset(payload, minimum_candles=1000)
    except ValueError as exc:
        assert "at least 1000 are required" in str(exc)
    else:
        raise AssertionError("Short history must not pass the 1,000-candle gate.")

import numpy as np
import pytest

from scripts import failed_breakout_sweep_backtest as exp


def flat_candles(n=500):
    return [
        {
            "time": 1700000040 + index * 60,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
        }
        for index in range(n)
    ]


def payload(rows):
    return {
        "timeframe": "1m",
        "symbol": "TEST",
        "market": "OTC",
        "candles": rows,
    }


def test_detects_upper_and_lower_failed_breakouts():
    rows = flat_candles()
    rows[100].update({"high": 101.5, "low": 99.8, "close": 100.8})
    rows[110].update({"high": 100.2, "low": 98.5, "close": 99.2})
    signals = exp.calculate_candidates(rows)
    by_index = {signal["signal_index"]: signal for signal in signals}
    assert by_index[100]["direction"] == "SELL"
    assert by_index[100]["sweep_side"] == "UPPER"
    assert by_index[110]["direction"] == "BUY"
    assert by_index[110]["sweep_side"] == "LOWER"


def test_double_sweep_is_excluded_as_intrabar_path_is_unknown():
    rows = flat_candles()
    rows[100].update({
        "high": 101.5,
        "low": 98.5,
        "close": 100.0,
    })
    assert 100 not in {
        signal["signal_index"] for signal in exp.calculate_candidates(rows)
    }


def test_prior_levels_exclude_current_candle_and_no_future_leakage():
    rows = flat_candles()
    rows[100].update({"high": 101.5, "low": 99.8, "close": 100.8})
    before = exp.calculate_candidates(rows)
    changed = [dict(row) for row in rows]
    for row in changed[101:]:
        row["open"] *= 1.5
        row["high"] *= 1.5
        row["low"] *= 1.5
        row["close"] *= 1.5
    after = exp.calculate_candidates(changed)
    assert [
        (item["signal_index"], item["direction"])
        for item in before if item["signal_index"] <= 100
    ] == [
        (item["signal_index"], item["direction"])
        for item in after if item["signal_index"] <= 100
    ]


def test_timestamp_schema_and_gap_rejection():
    rows = flat_candles()
    converted = [
        {"timestamp": row["time"],
         **{key: value for key, value in row.items() if key != "time"}}
        for row in rows
    ]
    assert len(exp.validate_history(payload(converted))) == len(rows)
    rows.pop(20)
    with pytest.raises(ValueError, match="Gapped"):
        exp.validate_history(payload(rows))


def test_invalid_ohlc_and_timeframe_are_rejected():
    rows = flat_candles()
    invalid = [dict(row) for row in rows]
    invalid[50]["high"] = 98.0
    with pytest.raises(ValueError, match="OHLC"):
        exp.validate_history(payload(invalid))
    with pytest.raises(ValueError, match="1-minute"):
        exp.validate_history({"timeframe": "5m", "candles": rows})


def test_outcome_classification_and_push_exclusion():
    assert exp.classify("SELL", 100, 99) == "WIN"
    assert exp.classify("SELL", 100, 101) == "LOSS"
    assert exp.classify("BUY", 100, 101) == "WIN"
    assert exp.classify("BUY", 100, 100) == "PUSH"
    metrics = exp.summarize([
        {"outcome": "WIN"}, {"outcome": "LOSS"}, {"outcome": "PUSH"}
    ])
    assert metrics["signals"] == 3
    assert metrics["decisive_signals"] == 2
    assert metrics["win_rate_excluding_pushes_percent"] == 50.0
    assert metrics["wilson_95_percent_interval"] is not None


def test_holdout_starts_after_chronological_split():
    rows = flat_candles()
    rows[360].update({"high": 101.5, "low": 99.8, "close": 100.8})
    result = exp.evaluate_asset(payload(rows))
    split = int(len(rows) * 0.70)
    assert result["split_timestamp"] == rows[split]["time"]
    for metrics in result["unseen_holdout"]["horizons_minutes"].values():
        assert metrics["signals"] == (
            metrics["wins"] + metrics["losses"] + metrics["pushes"]
        )
        assert set(metrics["by_sweep_side"]) == {"UPPER", "LOWER"}


def test_minimum_history_and_zero_trade_metrics():
    with pytest.raises(ValueError, match="At least 200"):
        exp.validate_history(payload(flat_candles(150)))
    metrics = exp.summarize([])
    assert metrics["signals"] == 0
    assert metrics["win_rate_excluding_pushes_percent"] is None
    assert metrics["wilson_95_percent_interval"] is None

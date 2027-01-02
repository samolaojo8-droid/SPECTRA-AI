import numpy as np
import pytest
from scripts import price_action_regime_backtest as exp


def candles(n=500):
    rows = []
    price = 100.0
    for i in range(n):
        change = 0.08 * np.sin(i * 0.19) + 0.025 * np.cos(i * 0.07)
        op = price
        price += change
        spread = 0.12 + abs(change) * 0.5
        rows.append({
            "time": 1700000040 + i * 60,
            "open": op,
            "high": max(op, price) + spread,
            "low": min(op, price) - spread,
            "close": price,
        })
    return rows


def payload(rows):
    return {"timeframe": "1m", "symbol": "TEST", "market": "OTC", "candles": rows}


def test_timestamp_schema_and_gap_rejection():
    data = candles()
    converted = [{"timestamp": r["time"], **{k: v for k, v in r.items() if k != "time"}} for r in data]
    assert len(exp.validate_history(payload(converted))) == len(data)
    data.pop(20)
    with pytest.raises(ValueError, match="Gapped"):
        exp.validate_history(payload(data))


def test_candidate_families_are_defined_and_no_future_leakage():
    data = candles()
    before = exp.calculate_candidates(data)
    changed = [dict(r) for r in data]
    for row in changed[400:]:
        for key in ("open", "high", "low", "close"):
            row[key] *= 1.7
    after = exp.calculate_candidates(changed)
    assert set(before) == {
        "momentum_continuation", "range_expansion_continuation",
        "wick_rejection_reversal", "efficiency_continuation",
    }
    assert sum(len(signals) for signals in before.values()) > 0
    for family in before:
        assert [(s["signal_index"], s["direction"]) for s in before[family]
                if s["signal_index"] < 400] == [
            (s["signal_index"], s["direction"]) for s in after[family]
            if s["signal_index"] < 400
        ]


def test_expiry_classification_and_push_exclusion():
    assert exp.classify("BUY", 10, 11) == "WIN"
    assert exp.classify("SELL", 10, 11) == "LOSS"
    assert exp.classify("BUY", 10, 10) == "PUSH"
    result = exp.summarize([
        {"outcome": "WIN"}, {"outcome": "LOSS"}, {"outcome": "PUSH"},
    ])
    assert result["signals"] == 3
    assert result["decisive_signals"] == 2
    assert result["win_rate_excluding_pushes_percent"] == 50.0


def test_chronological_holdout_starts_after_split_and_respects_expiry():
    data = candles(500)
    result = exp.evaluate_asset(payload(data))
    split = result["split_timestamp"]
    for family in result["unseen_holdout"].values():
        for metrics in family["horizons_minutes"].values():
            assert metrics["signals"] == metrics["wins"] + metrics["losses"] + metrics["pushes"]
            assert set(metrics["by_volatility_regime"]) == {"LOW", "NORMAL", "HIGH"}
            assert sum(
                group["signals"] for group in metrics["by_volatility_regime"].values()
            ) == metrics["signals"]
    assert split == data[int(len(data) * .70)]["time"]


def test_invalid_timeframe_and_minimum_history():
    with pytest.raises(ValueError, match="1-minute"):
        exp.validate_history({"timeframe": "5m", "candles": candles()})
    with pytest.raises(ValueError, match="At least 200"):
        exp.validate_history(payload(candles(150)))

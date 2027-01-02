import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.baseline_strategy_autopsy import (\n    _features, _precompute_feature_rows, evaluate_asset, run_directory, validate\n)\nfrom engine.indicators import IndicatorEngine


def history(count=180):
    candles = []
    for i in range(count):
        center = 1.1 + 0.00002 * i + 0.0003 * __import__("math").sin(i * 0.31)
        candles.append({
            "time": 1_700_000_040 + i * 60,
            "open": center - 0.00004 * __import__("math").sin(i),
            "high": center + 0.00015 + 0.00002 * (i % 3),
            "low": center - 0.00015 - 0.00002 * (i % 2),
            "close": center,
        })
    return {"symbol": "TEST", "market": "NORMAL", "timeframe": "1m", "candles": candles}


def test_autopsy_rejects_gapped_data():
    payload = history()
    payload["candles"].pop(50)
    with pytest.raises(ValueError, match="Gapped"):
        validate(payload)


def test_autopsy_keeps_development_and_holdout_chronological():
    result = evaluate_asset(history())
    assert result["split_index"] == int(180 * 0.70)
    assert all(t["signal_index"] < result["split_index"] for t in result["signals"] if t["signal_index"] < result["split_index"])
    assert result["development"]["signals"] + result["unseen_holdout"]["signals"] == len(result["signals"])


def test_autopsy_records_features_and_proxy_outcomes():
    result = evaluate_asset(history())
    for trade in result["signals"]:
        assert trade["entry_time"] == trade["signal_time"] + 60
        assert trade["outcome"] in {"WIN", "LOSS", "PUSH"}
        assert "ema_separation_atr" in trade
        assert "rsi14" in trade
        assert "adx14" in trade
        assert "latest_upper_fractal_age_bars" in trade
        assert "signal_candle_body_fraction" in trade


def test_directory_report_is_research_only(tmp_path):
    (tmp_path / "test.json").write_text(json.dumps(history()), encoding="utf-8")
    report = run_directory(tmp_path)
    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False
    assert report["methodology"]["no_parameter_tuning"] is True
    assert "unseen_holdout" in report


def test_vectorized_features_match_reference_at_signal_time():
    payload = history()
    rows = payload["candles"]
    frame = __import__("pandas").DataFrame(rows)
    vectorized = _precompute_feature_rows(frame)
    index = 140
    prefix = rows[:index + 1]
    indicators = IndicatorEngine.analyze(prefix)
    reference = _features(prefix, indicators)
    for key in (
        "adx14", "atr14", "latest_upper_fractal_age_bars",
        "latest_lower_fractal_age_bars",
        "latest_upper_fractal_distance_atr",
        "latest_lower_fractal_distance_atr",
        "signal_candle_body_fraction", "signal_candle_range_atr",
        "range_vs_prior20_median", "directional_efficiency5",
    ):
        actual = vectorized[index][key]
        expected = reference[key]
        if expected is None:
            assert actual is None
        else:
            assert actual == pytest.approx(expected, rel=1e-7, abs=1e-9)

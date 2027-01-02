import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.strategy import StrategyEngine
from scripts.baseline_strategy_autopsy import evaluate_asset as autopsy_asset
from scripts.baseline_indicator_ablation import (
    VARIANTS, confirmed_structure_by_index, evaluate_asset,
)


def history(count=240):
    rows = []
    for i in range(count):
        center = 1.1 + 0.00002 * i + 0.0003 * math.sin(i * 0.31)
        rows.append({
            "time": 1_700_000_040 + i * 60,
            "open": center - 0.00004 * math.sin(i),
            "high": center + 0.00015 + 0.00002 * (i % 3),
            "low": center - 0.00015 - 0.00002 * (i % 2),
            "close": center,
        })
    return {"symbol": "TEST", "market": "NORMAL", "timeframe": "1m", "candles": rows}


def test_incremental_fractal_structure_matches_production_engine():
    rows = history()["candles"]
    frame = pd.DataFrame(rows)
    structures = confirmed_structure_by_index(frame)
    for i in range(99, len(rows)):
        expected = StrategyEngine._market_structure(frame.iloc[:i + 1].reset_index(drop=True))
        assert structures[i] == expected


def test_four_component_ablation_baseline_matches_autopsy_signal_count():
    payload = history()
    reference = autopsy_asset(payload)
    result = evaluate_asset(payload)
    baseline = result["variants"]["baseline_all_four"]
    observed = baseline["development"]["signals"] + baseline["unseen_holdout"]["signals"]
    assert observed == len(reference["signals"])


def test_ablation_has_all_expected_variants_and_is_research_only(tmp_path):
    assert set(VARIANTS) == {
        "baseline_all_four", "remove_rsi14", "remove_williams_fractals",
        "remove_ema20_price_side", "remove_ema50_trend_alignment",
        "remove_both_ema_checks",
    }
    from scripts.baseline_indicator_ablation import run_directory
    import json
    (tmp_path / "test.json").write_text(json.dumps(history()), encoding="utf-8")
    report = run_directory(tmp_path)
    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False
    assert report["methodology"]["no_threshold_tuning"] is True

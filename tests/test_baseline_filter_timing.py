import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.baseline_filter_candidate_evaluation import evaluate as evaluate_filter
from scripts.baseline_entry_timing_research import evaluate_asset_timing
from scripts.baseline_strategy_autopsy import evaluate_asset, summarize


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


def test_filter_is_fixed_and_not_promoted():
    report = {
        "asset_results": [{
            "split_index": 100,
            "signals": [
                {"signal_index": 10, "outcome": "WIN", "adx14": 30, "price_distance_ema20_atr": 1.2},
                {"signal_index": 11, "outcome": "LOSS", "adx14": 20, "price_distance_ema20_atr": 1.2},
                {"signal_index": 120, "outcome": "WIN", "adx14": 30, "price_distance_ema20_atr": -1.3},
                {"signal_index": 121, "outcome": "LOSS", "adx14": 30, "price_distance_ema20_atr": 0.2},
            ]
        }]
    }
    result = evaluate_filter(report)
    assert result["production_decision"] == "NOT_PROMOTED"
    assert result["holdout_status"] == "EXPLORATORY_NOT_PRISTINE"
    assert result["results"]["development"]["filtered"]["signals"] == 1
    assert result["results"]["unseen_holdout"]["filtered"]["signals"] == 1


def test_immediate_timing_matches_baseline_outcomes():
    payload = history()
    baseline = evaluate_asset(payload)
    timing = evaluate_asset_timing(payload)
    assert timing["variants"]["0"]["development"]["signals"] == baseline["development"]["signals"]
    assert timing["variants"]["0"]["unseen_holdout"]["signals"] == baseline["unseen_holdout"]["signals"]
    assert timing["variants"]["0"]["development"]["wins"] == baseline["development"]["wins"]
    assert timing["variants"]["0"]["unseen_holdout"]["losses"] == baseline["unseen_holdout"]["losses"]


def test_delayed_entry_variants_are_reported_and_read_only():
    result = evaluate_asset_timing(history())
    assert set(result["variants"]) == {"0", "1", "2"}
    assert result["variants"]["1"]["description"].startswith("Wait one complete candle")
    assert result["variants"]["2"]["description"].startswith("Wait two complete candles")

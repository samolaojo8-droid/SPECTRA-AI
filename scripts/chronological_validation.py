"""Chronological development/holdout evaluation for fixed SPECTRA research strategies.

The first 70% of each asset's history is development data. The final 30% is
an unseen chronological holdout. Indicator warmup may use only candles before
the relevant evaluation boundary; no signal or outcome crosses the split.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.baseline_backtest import evaluate_history as evaluate_baseline
from scripts.expiration_comparison import compare_history
from scripts.trend_pullback_backtest import evaluate_history as evaluate_trend

SPLIT_RATIO = 0.70
BASELINE_WARMUP = 100
TREND_WARMUP = 60
MAX_EXPIRY_BARS = 3


def validate_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    from scripts.baseline_backtest import validate_history
    return validate_history(payload)


def summarize_trades(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    decisive = wins + losses
    return {
        "signals": len(trades), "wins": wins, "losses": losses, "pushes": pushes,
        "decisive": decisive,
        "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4) if decisive else None,
        "break_even_payout_percent": round(100 * losses / wins, 4) if wins else None,
    }


def evaluate_asset(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate_rows(payload)
    if len(rows) < 400:
        raise ValueError("At least 400 contiguous candles are required for a meaningful 70/30 split.")
    split = int(len(rows) * SPLIT_RATIO)
    # Development ends three bars before the split so even 3m outcomes stay
    # entirely inside development data.
    development_rows = rows[: split - MAX_EXPIRY_BARS]
    # Include only the minimum pre-split warmup; first eligible baseline
    # signal is at the first holdout candle, never before the split.
    baseline_holdout_rows = rows[split - (BASELINE_WARMUP - 1):]
    # Trend-Pullback has a 60-candle warmup and likewise starts after split.
    trend_holdout_rows = rows[split - (TREND_WARMUP - 1):]

    def pack(candles: list[dict[str, Any]]) -> dict[str, Any]:
        return {**payload, "timeframe": "1m", "candles": candles}

    development = pack(development_rows)
    baseline_holdout = pack(baseline_holdout_rows)
    trend_holdout = pack(trend_holdout_rows)

    dev_base = evaluate_baseline(development, expiration_seconds=60)
    dev_pair = compare_history(development)
    test_base = evaluate_baseline(baseline_holdout, expiration_seconds=60)
    test_pair = compare_history(baseline_holdout)
    dev_trend = evaluate_trend(development)
    test_trend = evaluate_trend(trend_holdout)

    # Explicitly prove the holdout's first eligible signal cannot predate split.
    split_timestamp = rows[split]["time"]
    test_baseline_times = [t["signal_time"] for t in test_base["trades"]]
    test_trend_times = [
        t["signal_time"]
        for expiry in test_trend["expiration_results"].values()
        for t in expiry["trades"]
    ]
    if any(t < split_timestamp for t in test_baseline_times + test_trend_times):
        raise ValueError("Holdout contains a pre-split signal.")

    return {
        "symbol": payload.get("symbol", "UNKNOWN"),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "total_candles": len(rows),
        "development": {
            "first_timestamp": rows[0]["time"],
            "last_timestamp": development_rows[-1]["time"],
            "candles": len(development_rows),
            "baseline_1m": summarize_trades(dev_base["trades"]),
            "baseline_paired_1m_2m": {
                "paired_signals": dev_pair["signals_paired"],
                "one_minute": dev_pair["one_minute_expiration"],
                "two_minute": dev_pair["two_minute_expiration"],
            },
            "trend_pullback_paired_1m_2m_3m": dev_trend["aggregate_paired_results"] if "aggregate_paired_results" in dev_trend else dev_trend["paired_expiration_results"],
        },
        "unseen_holdout": {
            "first_timestamp": split_timestamp,
            "last_timestamp": rows[-1]["time"],
            "candles_including_warmup": len(baseline_holdout_rows),
            "baseline_1m": summarize_trades(test_base["trades"]),
            "baseline_paired_1m_2m": {
                "paired_signals": test_pair["signals_paired"],
                "one_minute": test_pair["one_minute_expiration"],
                "two_minute": test_pair["two_minute_expiration"],
            },
            "trend_pullback_paired_1m_2m_3m": test_trend["paired_expiration_results"],
            "first_baseline_signal_timestamp": min(test_baseline_times) if test_baseline_times else None,
            "first_trend_signal_timestamp": min(test_trend_times) if test_trend_times else None,
        },
        "split_policy": "first 70% development; final 30% unseen chronological holdout",
        "holdout_used_for_tuning": False,
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def run_directory(input_dir: Path) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            assets.append(evaluate_asset(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    return {
        "application": "SPECTRA-AI",
        "experiment": "fixed_strategy_chronological_development_vs_unseen_holdout",
        "assets_processed": len(assets), "assets_rejected": len(rejected),
        "asset_results": assets, "rejected_assets": rejected,
        "strategy_baseline": "EMA20_EMA50_RSI14_CONFIRMED_WILLIAMS_FRACTALS",
        "strategy_experiment": "separate_trend_pullback_using_same_four_indicators",
        "parameters_changed": False,
        "holdout_used_for_tuning": False,
        "methodology": "Per asset, split contiguous 1m candles chronologically 70/30. Development outcomes are kept before the split. Holdout evaluation begins at or after the split and uses only preceding candles for indicator warmup. All 1m/2m/3m outcomes remain within their own period.",
        "limitations": "A 500-candle history leaves a small holdout after indicator warmup. Treat small signal counts as inconclusive. Cross-asset and overlapping signals are correlated. Candle-open/close outcomes approximate platform timing; no intrabar path, latency, slippage, fees, or historical payout.",
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/chronological-validation/report.json")
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Assets processed: {report['assets_processed']} | rejected: {report['assets_rejected']}")
    print("Chronological split: 70% development / 30% unseen holdout")
    print("Holdout used for tuning: false")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Leakage-aware, read-only backtest of the unchanged four-check baseline."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any
import sys

import pandas as pd

# Running ``python scripts/<name>.py`` places the scripts directory at
# sys.path[0], not the repository root. Add the root so project packages
# (including ``engine``) resolve in GitHub Actions and direct CLI execution.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine

WARMUP_CANDLES = 100


def validate_history(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("timeframe") != "1m":
        raise ValueError("Input must contain 1-minute candle history.")
    candles = payload.get("candles")
    if not isinstance(candles, list) or len(candles) < WARMUP_CANDLES + 2:
        raise ValueError("At least 102 candles are required for warmup and forward outcomes.")
    required = ("open", "high", "low", "close")
    normalized = []
    for row in candles:
        if not isinstance(row, dict):
            raise ValueError("Candle is missing required fields.")
        # Pocket Option/BOV2 exports use timestamp; internal stores use time.
        timestamp_key = "time" if "time" in row else "timestamp"
        if timestamp_key not in row or any(key not in row for key in required):
            raise ValueError("Candle is missing required fields.")
        item = {}
        for key in ("time", *required):
            source_key = timestamp_key if key == "time" else key
            try:
                value = float(row[source_key])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Candle contains a non-numeric field.") from exc
            if not math.isfinite(value):
                raise ValueError("Candle contains a non-finite field.")
            item[key] = int(value) if key == "time" else value
        if item["time"] <= 0 or item["time"] % 60:
            raise ValueError("Candle timestamps must align to one-minute boundaries.")
        if item["open"] <= 0 or item["high"] <= 0 or item["low"] <= 0 or item["close"] <= 0:
            raise ValueError("Candle prices must be positive.")
        if item["high"] < max(item["open"], item["close"], item["low"]):
            raise ValueError("Invalid candle high.")
        if item["low"] > min(item["open"], item["close"], item["high"]):
            raise ValueError("Invalid candle low.")
        normalized.append(item)
    timestamps = [row["time"] for row in normalized]
    if timestamps != sorted(timestamps) or len(timestamps) != len(set(timestamps)):
        raise ValueError("Candle timestamps must be unique and ascending.")
    if any(b - a != 60 for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError("Gapped history is not eligible for this backtest.")
    return normalized


def evaluate_history(
    payload: dict[str, Any],
    expiration_seconds: int = 60,
    comparison_horizon_seconds: int | None = None,
) -> dict[str, Any]:
    if expiration_seconds not in {60, 120}:
        raise ValueError("Expiration must be 60 or 120 seconds.")
    if comparison_horizon_seconds is not None and comparison_horizon_seconds not in {60, 120}:
        raise ValueError("Comparison horizon must be 60 or 120 seconds.")
    candles = validate_history(payload)
    expiration_bars = expiration_seconds // 60
    horizon_bars = (comparison_horizon_seconds or expiration_seconds) // 60
    if horizon_bars < expiration_bars:
        raise ValueError("Comparison horizon cannot be shorter than expiration.")
    symbol = str(payload.get("symbol") or "UNKNOWN")
    market = str(payload.get("market") or "UNKNOWN").upper()
    records = []
    for signal_index in range(WARMUP_CANDLES - 1, len(candles) - horizon_bars):
        # Only candles through signal_index are visible to the signal engine.
        visible = candles[: signal_index + 1]
        indicators = IndicatorEngine.analyze(visible)
        strategy = StrategyEngine.analyze(visible, indicators)
        if strategy.get("signal") not in {"BUY", "SELL"} or strategy.get("score") != 100:
            continue

        # Model a signal after the completed bar, entry at the next bar open,
        # and expiry at the close of the selected 1m/2m horizon. No intrabar peeking.
        entry_bar = candles[signal_index + 1]
        expiry_bar = candles[signal_index + expiration_bars]
        entry_price = float(entry_bar["open"])
        expiry_price = float(expiry_bar["close"])
        if strategy["signal"] == "BUY":
            outcome = "WIN" if expiry_price > entry_price else "LOSS" if expiry_price < entry_price else "PUSH"
        else:
            outcome = "WIN" if expiry_price < entry_price else "LOSS" if expiry_price > entry_price else "PUSH"
        records.append({
            "signal_time": candles[signal_index]["time"],
            "entry_time": entry_bar["time"],
            "expiry_time": entry_bar["time"] + expiration_seconds,
            "direction": strategy["signal"],
            "entry_price": entry_price,
            "expiry_price": expiry_price,
            "outcome": outcome,
        })

    wins = sum(row["outcome"] == "WIN" for row in records)
    losses = sum(row["outcome"] == "LOSS" for row in records)
    pushes = sum(row["outcome"] == "PUSH" for row in records)
    decisive = wins + losses
    return {
        "symbol": symbol,
        "market": market,
        "timeframe": "1m",
        "expiration_seconds": expiration_seconds,
        "history_candles": len(candles),
        "warmup_candles": WARMUP_CANDLES,
        "signals": len(records),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4) if decisive else None,
        "break_even_payout_percent": round(100 * losses / wins, 4) if wins else None,
        "payout_used": False,
        "trades": records,
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
    }


def run_directory(
    input_dir: Path,
    expiration_seconds: int = 60,
    comparison_horizon_seconds: int | None = None,
) -> dict[str, Any]:
    results = []
    for path in sorted(input_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        try:
            results.append(evaluate_history(payload, expiration_seconds, comparison_horizon_seconds))
        except ValueError as exc:
            results.append({"file": path.name, "status": "REJECTED", "reason": str(exc)})
    valid = [row for row in results if "signals" in row]
    total_wins = sum(row["wins"] for row in valid)
    total_losses = sum(row["losses"] for row in valid)
    total_pushes = sum(row["pushes"] for row in valid)
    decisive = total_wins + total_losses
    return {
        "application": "SPECTRA-AI",
        "method": "rolling_prefix_no_lookahead_next_bar_open_to_close",
        "strategy": "EMA20_EMA50_RSI14_CONFIRMED_WILLIAMS_FRACTALS",
        "timeframe": "1m",
        "expiration_seconds": expiration_seconds,
        "assets_processed": len(valid),
        "assets_rejected": len(results) - len(valid),
        "total_signals": sum(row["signals"] for row in valid),
        "wins": total_wins,
        "losses": total_losses,
        "pushes": total_pushes,
        "aggregate_win_rate_excluding_pushes_percent": round(100 * total_wins / decisive, 4) if decisive else None,
        "payout_used": False,
        "asset_results": results,
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "warning": "Exploratory 500-candle sample only; not evidence of durable profitability. No fees, payout history, or execution slippage modeled.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/baseline-backtest/report.json")
    parser.add_argument("--expiration-seconds", type=int, choices=(60, 120), default=60)
    parser.add_argument("--comparison-horizon-seconds", type=int, choices=(60, 120))
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir), args.expiration_seconds, args.comparison_horizon_seconds)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Assets processed: {report['assets_processed']}")
    print(f"Signals: {report['total_signals']} | W/L/P: {report['wins']}/{report['losses']}/{report['pushes']}")
    print(f"Aggregate win rate excluding pushes: {report['aggregate_win_rate_excluding_pushes_percent']}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

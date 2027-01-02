"""Pre-registered price-action and volatility-regime diagnostic (research only).

Tests four distinct candle/price behaviours without indicator stacking:
1. Three-bar directional momentum continuation.
2. Large-body, range-expansion continuation.
3. Long-wick rejection / close-location reversal.
4. Five-bar directional efficiency continuation.

Signals are formed only from completed candle t; modeled entry is candle t+1 open.
Forward outcomes are measured at 1m, 2m and 3m closes. A chronological 70/30
split is applied per asset. No parameter search or holdout tuning is performed.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

HORIZONS = (1, 2, 3)
WARMUP = 60
PAYOUTS = (70, 80, 90, 95)


def validate_history(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("timeframe") != "1m":
        raise ValueError("Input must contain 1-minute candles.")
    source = payload.get("candles")
    if not isinstance(source, list) or len(source) < 200:
        raise ValueError("At least 200 candles are required.")
    rows = []
    for raw in source:
        if not isinstance(raw, dict):
            raise ValueError("Invalid candle row.")
        key = "time" if "time" in raw else "timestamp"
        try:
            row = {k: float(raw[k]) for k in ("open", "high", "low", "close")}
            row["time"] = int(float(raw[key]))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Invalid candle fields.") from exc
        if any(not math.isfinite(row[k]) or row[k] <= 0 for k in ("open", "high", "low", "close")):
            raise ValueError("Prices must be finite and positive.")
        if row["time"] <= 0 or row["time"] % 60:
            raise ValueError("Timestamps must align to minute boundaries.")
        if row["high"] < max(row["open"], row["close"], row["low"]):
            raise ValueError("Invalid OHLC range.")
        if row["low"] > min(row["open"], row["close"], row["high"]):
            raise ValueError("Invalid OHLC range.")
        rows.append(row)
    times = [r["time"] for r in rows]
    if times != sorted(times) or len(times) != len(set(times)):
        raise ValueError("Timestamps must be unique and ascending.")
    if any(b - a != 60 for a, b in zip(times, times[1:])):
        raise ValueError("Gapped history is not eligible.")
    return rows


def build_features(rows: list[dict[str, Any]]) -> pd.DataFrame:
    f = pd.DataFrame(rows)
    previous_close = f.close.shift(1)
    true_range = pd.concat(
        [f.high - f.low, (f.high - previous_close).abs(), (f.low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    f["atr14"] = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    f["range"] = f.high - f.low
    f["body"] = f.close - f.open
    f["body_fraction"] = f.body.abs() / f.range.replace(0, np.nan)
    f["range_median20"] = f.range.shift(1).rolling(20, min_periods=20).median()
    f["atr_median50"] = f.atr14.shift(1).rolling(50, min_periods=50).median()
    f["momentum3_atr"] = (f.close - f.close.shift(3)) / f.atr14.replace(0, np.nan)
    moves = f.close.diff().abs()
    f["efficiency5"] = (
        (f.close - f.close.shift(5)).abs()
        / moves.rolling(5, min_periods=5).sum().replace(0, np.nan)
    )
    f["net_move5"] = f.close - f.close.shift(5)
    f["lower_wick_fraction"] = (
        f[["open", "close"]].min(axis=1) - f.low
    ) / f.range.replace(0, np.nan)
    f["upper_wick_fraction"] = (
        f.high - f[["open", "close"]].max(axis=1)
    ) / f.range.replace(0, np.nan)
    f["close_location"] = (f.close - f.low) / f.range.replace(0, np.nan)
    f["range_expansion"] = f.range / f.range_median20.replace(0, np.nan)
    f["volatility_ratio"] = f.atr14 / f.atr_median50.replace(0, np.nan)
    return f


def calculate_candidates(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    f = build_features(rows)
    names = ("momentum_continuation", "range_expansion_continuation",
             "wick_rejection_reversal", "efficiency_continuation")
    candidates = {name: [] for name in names}
    for i in range(WARMUP, len(f) - max(HORIZONS)):
        r = f.iloc[i]
        required = ("atr14", "momentum3_atr", "body_fraction", "range_expansion",
                    "lower_wick_fraction", "upper_wick_fraction", "close_location",
                    "efficiency5", "net_move5", "volatility_ratio")
        if not all(np.isfinite(float(r[k])) for k in required):
            continue
        common = {
            "signal_index": i, "signal_time": int(r.time),
            "volatility_regime": "HIGH" if r.volatility_ratio >= 1.25 else
                                 "LOW" if r.volatility_ratio <= 0.80 else "NORMAL",
        }
        if r.momentum3_atr >= 0.50:
            candidates[names[0]].append({**common, "direction": "BUY"})
        elif r.momentum3_atr <= -0.50:
            candidates[names[0]].append({**common, "direction": "SELL"})
        if r.range_expansion >= 1.50 and r.body_fraction >= 0.60:
            if r.body > 0:
                candidates[names[1]].append({**common, "direction": "BUY"})
            elif r.body < 0:
                candidates[names[1]].append({**common, "direction": "SELL"})
        if r.lower_wick_fraction >= 0.55 and r.close_location >= 0.70:
            candidates[names[2]].append({**common, "direction": "BUY"})
        elif r.upper_wick_fraction >= 0.55 and r.close_location <= 0.30:
            candidates[names[2]].append({**common, "direction": "SELL"})
        if r.efficiency5 >= 0.60 and r.net_move5 > 0:
            candidates[names[3]].append({**common, "direction": "BUY"})
        elif r.efficiency5 >= 0.60 and r.net_move5 < 0:
            candidates[names[3]].append({**common, "direction": "SELL"})
    return candidates


def classify(direction: str, entry: float, expiry: float) -> str:
    if entry == expiry:
        return "PUSH"
    won = expiry > entry if direction == "BUY" else expiry < entry
    return "WIN" if won else "LOSS"


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    decisive = wins + losses
    return {
        "signals": len(trades), "wins": wins, "losses": losses, "pushes": pushes,
        "decisive_signals": decisive,
        "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4) if decisive else None,
        "break_even_payout_percent": round(100 * losses / wins, 4) if wins else None,
        "hypothetical_roi_percent_by_payout": {
            str(p): round((wins * p - losses * 100) / decisive, 4) if decisive else None
            for p in PAYOUTS
        },
    }


def evaluate_candidates(rows: list[dict[str, Any]], candidates: dict[str, list[dict[str, Any]]],
                        start: int, end: int) -> dict[str, Any]:
    output = {}
    for name, signals in candidates.items():
        eligible = [s for s in signals if s["signal_index"] >= max(start, WARMUP)
                    and s["signal_index"] + max(HORIZONS) < end]
        by_horizon = {}
        for horizon in HORIZONS:
            trades = []
            for signal in eligible:
                i = signal["signal_index"]
                entry = rows[i + 1]["open"]
                expiry = rows[i + horizon]["close"]
                trades.append({**signal, "outcome": classify(signal["direction"], entry, expiry)})
            regime_groups = {}
            for regime in ("LOW", "NORMAL", "HIGH"):
                regime_trades = [
                    trade for trade in trades
                    if trade["volatility_regime"] == regime
                ]
                regime_groups[regime] = summarize(regime_trades)
            metrics = summarize(trades)
            metrics["by_volatility_regime"] = regime_groups
            by_horizon[str(horizon)] = metrics
        output[name] = {"candidate_count": len(eligible), "horizons_minutes": by_horizon}
    return output


def evaluate_asset(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate_history(payload)
    split = int(len(rows) * 0.70)
    candidates = calculate_candidates(rows)
    return {
        "symbol": payload.get("symbol", "UNKNOWN"),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "candles": len(rows), "split_timestamp": rows[split]["time"],
        "development": evaluate_candidates(rows, candidates, WARMUP, split),
        "unseen_holdout": evaluate_candidates(rows, candidates, split, len(rows)),
    }


def _aggregate_asset_results(assets: list[dict[str, Any]], period: str) -> dict[str, Any]:
    names = ("momentum_continuation", "range_expansion_continuation",
             "wick_rejection_reversal", "efficiency_continuation")
    result = {}
    for name in names:
        result[name] = {}
        for horizon in HORIZONS:
            # Aggregate sufficient statistics, never average per-asset percentages.
            metrics = [a[period][name]["horizons_minutes"][str(horizon)] for a in assets]
            trades = ([{"outcome": "WIN"}] * sum(m["wins"] for m in metrics)
                      + [{"outcome": "LOSS"}] * sum(m["losses"] for m in metrics)
                      + [{"outcome": "PUSH"}] * sum(m["pushes"] for m in metrics))
            combined = summarize(trades)
            combined["by_volatility_regime"] = {}
            for regime in ("LOW", "NORMAL", "HIGH"):
                regime_metrics = [m["by_volatility_regime"][regime] for m in metrics]
                regime_trades = (
                    [{"outcome": "WIN"}] * sum(m["wins"] for m in regime_metrics)
                    + [{"outcome": "LOSS"}] * sum(m["losses"] for m in regime_metrics)
                    + [{"outcome": "PUSH"}] * sum(m["pushes"] for m in regime_metrics)
                )
                combined["by_volatility_regime"][regime] = summarize(regime_trades)
            result[name][str(horizon)] = combined
    return result


def _market_breakdown(assets: list[dict[str, Any]], period: str) -> dict[str, Any]:
    output = {}
    for market in ("NORMAL", "OTC"):
        subset = [a for a in assets if a["market"] == market]
        output[market] = {
            "assets": len(subset),
            "candidates": _aggregate_asset_results(subset, period) if subset else {},
        }
    return output


def run_directory(input_dir: Path) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            assets.append(evaluate_asset(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    return {
        "application": "SPECTRA-AI",
        "experiment": "price_action_and_volatility_regime_diagnostic",
        "assets_processed": len(assets), "assets_rejected": len(rejected),
        "total_candles": sum(a["candles"] for a in assets),
        "development": _aggregate_asset_results(assets, "development"),
        "unseen_holdout": _aggregate_asset_results(assets, "unseen_holdout"),
        "holdout_by_market": _market_breakdown(assets, "unseen_holdout"),
        "asset_results": assets, "rejected_assets": rejected,
        "fixed_hypotheses": {
            "momentum_continuation": "3-bar close displacement >= 0.50 ATR; predict displacement direction",
            "range_expansion_continuation": "range >= 1.50x preceding 20-bar median and body >= 60% of range; predict body direction",
            "wick_rejection_reversal": "lower/upper wick >= 55% of range and close in outer 30% toward reversal",
            "efficiency_continuation": "5-bar directional efficiency >= 0.60; predict net displacement direction",
            "volatility_regime": "ATR14 / preceding 50-bar median ATR; HIGH >= 1.25, LOW <= 0.80, otherwise NORMAL",
            "entry": "next 1m candle open after completed feature candle",
            "expirations_minutes": list(HORIZONS),
            "chronological_split": "70% development / 30% unseen holdout per asset",
        },
        "holdout_used_for_tuning": False,
        "research_only": True, "trading_enabled": False, "orders_placed": False,
        "limitations": (
            "Screening diagnostic, not proof of an edge. Per-minute observations and "
            "cross-asset outcomes overlap and are correlated. OHLC entry/expiry is an "
            "approximation; no intrabar path, latency, slippage, fees or historical payout. "
            "Volatility regime is descriptive, not a directional signal."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/price-action-regime/report.json")
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    if not report["assets_processed"]:
        raise SystemExit("No eligible asset histories were processed.")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Assets processed: {report['assets_processed']} | rejected: {report['assets_rejected']}")
    print(f"Total candles: {report['total_candles']}")
    for name, horizons in report["unseen_holdout"].items():
        for horizon, metrics in horizons.items():
            print(f"{name} {horizon}m: {metrics['signals']} signals | "
                  f"W/L/P {metrics['wins']}/{metrics['losses']}/{metrics['pushes']} | "
                  f"win rate {metrics['win_rate_excluding_pushes_percent']}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

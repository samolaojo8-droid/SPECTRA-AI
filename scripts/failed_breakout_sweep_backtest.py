"""Fixed failed-breakout / liquidity-sweep reversal diagnostic (research only).

A prior 20-bar high/low is computed from completed candles strictly before t.
A sweep must penetrate that level by at least 0.05 ATR(14), then close back
inside the prior range on candle t. Upper sweeps predict SELL; lower sweeps
predict BUY. Candles that sweep both sides are excluded because OHLC cannot
reconstruct their intrabar path. Entry is the next candle open; outcomes are
measured at 1m, 2m and 3m closes. No parameter search or holdout tuning.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

LOOKBACK = 20
ATR_PERIOD = 14
MIN_SWEEP_ATR = 0.05
HORIZONS = (1, 2, 3)
WARMUP = max(LOOKBACK + 1, ATR_PERIOD * 3)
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
        if any(not math.isfinite(row[k]) or row[k] <= 0
               for k in ("open", "high", "low", "close")):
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
    frame = pd.DataFrame(rows)
    previous_close = frame.close.shift(1)
    true_range = pd.concat(
        [frame.high - frame.low,
         (frame.high - previous_close).abs(),
         (frame.low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    frame["atr14"] = true_range.ewm(
        alpha=1 / ATR_PERIOD, adjust=False, min_periods=ATR_PERIOD
    ).mean()
    # Shift before rolling: the current sweep candle cannot define its own level.
    frame["prior_high"] = frame.high.shift(1).rolling(
        LOOKBACK, min_periods=LOOKBACK
    ).max()
    frame["prior_low"] = frame.low.shift(1).rolling(
        LOOKBACK, min_periods=LOOKBACK
    ).min()
    frame["upper_penetration_atr"] = (
        frame.high - frame.prior_high
    ) / frame.atr14.replace(0, np.nan)
    frame["lower_penetration_atr"] = (
        frame.prior_low - frame.low
    ) / frame.atr14.replace(0, np.nan)
    return frame


def calculate_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    frame = build_features(rows)
    signals = []
    for i in range(WARMUP, len(frame) - max(HORIZONS)):
        candle = frame.iloc[i]
        required = ("atr14", "prior_high", "prior_low",
                    "upper_penetration_atr", "lower_penetration_atr")
        if not all(np.isfinite(float(candle[key])) for key in required):
            continue
        upper = (
            candle.high > candle.prior_high
            and candle.close < candle.prior_high
            and candle.upper_penetration_atr >= MIN_SWEEP_ATR
        )
        lower = (
            candle.low < candle.prior_low
            and candle.close > candle.prior_low
            and candle.lower_penetration_atr >= MIN_SWEEP_ATR
        )
        # OHLC does not reveal which boundary was hit first if both were swept.
        if upper == lower:
            continue
        signals.append({
            "signal_index": i,
            "signal_time": int(candle.time),
            "direction": "SELL" if upper else "BUY",
            "sweep_side": "UPPER" if upper else "LOWER",
            "level": float(candle.prior_high if upper else candle.prior_low),
            "penetration_atr": float(
                candle.upper_penetration_atr if upper
                else candle.lower_penetration_atr
            ),
        })
    return signals


def classify(direction: str, entry: float, expiry: float) -> str:
    if entry == expiry:
        return "PUSH"
    won = expiry < entry if direction == "SELL" else expiry > entry
    return "WIN" if won else "LOSS"


def wilson_interval(wins: int, decisive: int) -> list[float] | None:
    if decisive == 0:
        return None
    z = 1.959963984540054
    p = wins / decisive
    denominator = 1 + z * z / decisive
    center = (p + z * z / (2 * decisive)) / denominator
    margin = z * math.sqrt(
        p * (1 - p) / decisive + z * z / (4 * decisive * decisive)
    ) / denominator
    return [round(100 * (center - margin), 4),
            round(100 * (center + margin), 4)]


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    decisive = wins + losses
    return {
        "signals": len(trades), "wins": wins, "losses": losses,
        "pushes": pushes, "decisive_signals": decisive,
        "win_rate_excluding_pushes_percent": (
            round(100 * wins / decisive, 4) if decisive else None
        ),
        "wilson_95_percent_interval": wilson_interval(wins, decisive),
        "break_even_payout_percent": (
            round(100 * losses / wins, 4) if wins else None
        ),
        "hypothetical_roi_percent_by_payout": {
            str(payout): round(
                (wins * payout - losses * 100) / decisive, 4
            ) if decisive else None
            for payout in PAYOUTS
        },
    }


def evaluate_period(rows: list[dict[str, Any]], signals: list[dict[str, Any]],
                    start: int, end: int) -> dict[str, Any]:
    eligible = [
        signal for signal in signals
        if signal["signal_index"] >= max(start, WARMUP)
        and signal["signal_index"] + max(HORIZONS) < end
    ]
    result = {}
    for horizon in HORIZONS:
        trades = []
        for signal in eligible:
            index = signal["signal_index"]
            entry = rows[index + 1]["open"]
            expiry = rows[index + horizon]["close"]
            trades.append({
                **signal,
                "outcome": classify(signal["direction"], entry, expiry),
            })
        by_side = {}
        for side in ("UPPER", "LOWER"):
            by_side[side] = summarize(
                [trade for trade in trades if trade["sweep_side"] == side]
            )
        result[str(horizon)] = {
            **summarize(trades),
            "by_sweep_side": by_side,
        }
    return {"candidate_count": len(eligible), "horizons_minutes": result}


def evaluate_asset(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate_history(payload)
    split = int(len(rows) * 0.70)
    signals = calculate_candidates(rows)
    return {
        "symbol": payload.get("symbol", "UNKNOWN"),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "candles": len(rows),
        "split_timestamp": rows[split]["time"],
        "development": evaluate_period(rows, signals, WARMUP, split),
        "unseen_holdout": evaluate_period(rows, signals, split, len(rows)),
    }


def aggregate(assets: list[dict[str, Any]], period: str) -> dict[str, Any]:
    output = {}
    for horizon in HORIZONS:
        metrics = [
            asset[period]["horizons_minutes"][str(horizon)]
            for asset in assets
        ]
        combined_trades = (
            [{"outcome": "WIN"}] * sum(item["wins"] for item in metrics)
            + [{"outcome": "LOSS"}] * sum(item["losses"] for item in metrics)
            + [{"outcome": "PUSH"}] * sum(item["pushes"] for item in metrics)
        )
        combined = summarize(combined_trades)
        combined["by_sweep_side"] = {}
        for side in ("UPPER", "LOWER"):
            side_metrics = [item["by_sweep_side"][side] for item in metrics]
            side_trades = (
                [{"outcome": "WIN"}] * sum(item["wins"] for item in side_metrics)
                + [{"outcome": "LOSS"}] * sum(item["losses"] for item in side_metrics)
                + [{"outcome": "PUSH"}] * sum(item["pushes"] for item in side_metrics)
            )
            combined["by_sweep_side"][side] = summarize(side_trades)
        output[str(horizon)] = combined
    return output


def market_breakdown(assets: list[dict[str, Any]], period: str) -> dict[str, Any]:
    result = {}
    for market in ("NORMAL", "OTC"):
        subset = [asset for asset in assets if asset["market"] == market]
        result[market] = {
            "assets": len(subset),
            "metrics": aggregate(subset, period) if subset else {},
        }
    return result


def run_directory(input_dir: Path) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            assets.append(evaluate_asset(
                json.loads(path.read_text(encoding="utf-8"))
            ))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    if not assets:
        raise ValueError("No eligible asset histories were processed.")
    return {
        "application": "SPECTRA-AI",
        "experiment": "failed_breakout_liquidity_sweep_reversal",
        "assets_processed": len(assets),
        "assets_rejected": len(rejected),
        "total_candles": sum(asset["candles"] for asset in assets),
        "development": aggregate(assets, "development"),
        "unseen_holdout": aggregate(assets, "unseen_holdout"),
        "holdout_by_market": market_breakdown(assets, "unseen_holdout"),
        "asset_results": assets,
        "rejected_assets": rejected,
        "fixed_hypothesis": {
            "lookback_bars": LOOKBACK,
            "atr_period": ATR_PERIOD,
            "minimum_penetration_atr": MIN_SWEEP_ATR,
            "upper_sweep": "high exceeds prior 20-bar high by >= 0.05 ATR and close returns below that high; predict SELL",
            "lower_sweep": "low breaches prior 20-bar low by >= 0.05 ATR and close returns above that low; predict BUY",
            "ambiguous_candle": "exclude candles sweeping both boundaries; OHLC cannot establish intrabar order",
            "entry": "next 1m candle open after completed sweep candle",
            "expirations_minutes": list(HORIZONS),
            "chronological_split": "70% development / 30% unseen holdout per asset",
        },
        "holdout_used_for_tuning": False,
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "limitations": (
            "Screening diagnostic, not proof of an edge. Per-minute observations "
            "and cross-asset outcomes overlap and are correlated; Wilson intervals "
            "assume independent observations and are descriptive only. OHLC cannot "
            "reconstruct intrabar path; ambiguous double sweeps are excluded. "
            "Entry/expiry omit latency, slippage, fees and historical payout."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument(
        "--output",
        default="artifacts/failed-breakout-sweep/report.json",
    )
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"Assets processed: {report['assets_processed']} | "
        f"rejected: {report['assets_rejected']}"
    )
    print(f"Total candles: {report['total_candles']}")
    for horizon, metrics in report["unseen_holdout"].items():
        print(
            f"Liquidity sweep {horizon}m: {metrics['signals']} signals | "
            f"W/L/P {metrics['wins']}/{metrics['losses']}/{metrics['pushes']} | "
            f"win rate {metrics['win_rate_excluding_pushes_percent']} | "
            f"95% Wilson interval {metrics['wilson_95_percent_interval']}"
        )
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

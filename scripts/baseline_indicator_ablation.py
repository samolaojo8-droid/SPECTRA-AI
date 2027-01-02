"""Read-only ablation study of the production EMA20/EMA50 + RSI14 + Williams Fractals.

Each ablation removes one existing condition while preserving the other
conditions. No thresholds are tuned and no live/production code is changed.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine
from scripts.baseline_strategy_autopsy import SPLIT, WARMUP, summarize, validate

VARIANTS = (
    "baseline_all_four",
    "remove_rsi14",
    "remove_williams_fractals",
    "remove_ema20_price_side",
    "remove_ema50_trend_alignment",
    "remove_both_ema_checks",
)


def confirmed_structure_by_index(frame: pd.DataFrame) -> list[str]:
    """Incrementally reproduce StrategyEngine's confirmed 5-candle structure."""
    highs = frame.high.to_numpy(dtype=float)
    lows = frame.low.to_numpy(dtype=float)
    swing_highs: list[tuple[int, float]] = []
    swing_lows: list[tuple[int, float]] = []
    result = ["UNKNOWN"] * len(frame)

    for i in range(len(frame)):
        j = i - 2
        if j >= 2:
            if (
                highs[j] > highs[j - 1] and highs[j] > highs[j - 2]
                and highs[j] > highs[j + 1] and highs[j] > highs[j + 2]
            ):
                swing_highs.append((j, highs[j]))
            if (
                lows[j] < lows[j - 1] and lows[j] < lows[j - 2]
                and lows[j] < lows[j + 1] and lows[j] < lows[j + 2]
            ):
                swing_lows.append((j, lows[j]))

        if len(swing_highs) < 2 or len(swing_lows) < 2:
            continue
        previous_high, latest_high = swing_highs[-2][1], swing_highs[-1][1]
        previous_low, latest_low = swing_lows[-2][1], swing_lows[-1][1]
        if latest_high > previous_high and latest_low > previous_low:
            result[i] = "BULLISH"
        elif latest_high < previous_high and latest_low < previous_low:
            result[i] = "BEARISH"
        else:
            result[i] = "RANGING"
    return result


def _rsi_confirms(direction: str, rsi: float) -> bool:
    return (52 <= rsi <= 65) if direction == "BUY" else (35 <= rsi <= 48)


def _structure_confirms(direction: str, structure: str) -> bool:
    return structure == ("BULLISH" if direction == "BUY" else "BEARISH")


def _directional_outcome(direction: str, entry: float, expiry: float) -> str:
    if expiry == entry:
        return "PUSH"
    return "WIN" if (expiry > entry if direction == "BUY" else expiry < entry) else "LOSS"


def evaluate_asset(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate(payload)
    frame = pd.DataFrame(rows)
    close = frame.close
    ema20 = IndicatorEngine.calculate_ema(close, 20).to_numpy(dtype=float)
    ema50 = IndicatorEngine.calculate_ema(close, 50).to_numpy(dtype=float)
    rsi = IndicatorEngine.calculate_rsi(close, 14).to_numpy(dtype=float)
    structures = confirmed_structure_by_index(frame)
    split = int(len(rows) * SPLIT)
    trades: dict[str, list[dict[str, Any]]] = {name: [] for name in VARIANTS}

    for i in range(WARMUP - 1, len(rows) - 1):
        price, e20, e50, momentum = price_values = (
            float(rows[i]["close"]), float(ema20[i]), float(ema50[i]), float(rsi[i])
        )
        if not all(math.isfinite(v) for v in price_values):
            continue

        full_direction = (
            "BUY" if price > e20 > e50 else
            "SELL" if price < e20 < e50 else None
        )
        ema20_trend_direction = (
            "BUY" if e20 > e50 else "SELL" if e20 < e50 else None
        )
        price_side_direction = (
            "BUY" if price > e20 else "SELL" if price < e20 else None
        )
        # RSI-only direction is used solely for the deliberately broad
        # two-component diagnostic; it is not proposed as a strategy.
        rsi_direction = (
            "BUY" if 52 <= momentum <= 65 else
            "SELL" if 35 <= momentum <= 48 else None
        )
        structure = structures[i]
        entry, expiry = rows[i + 1]["open"], rows[i + 1]["close"]
        candidates: dict[str, str | None] = {
            "baseline_all_four": (
                full_direction if full_direction
                and _rsi_confirms(full_direction, momentum)
                and _structure_confirms(full_direction, structure) else None
            ),
            "remove_rsi14": (
                full_direction if full_direction
                and _structure_confirms(full_direction, structure) else None
            ),
            "remove_williams_fractals": (
                full_direction if full_direction
                and _rsi_confirms(full_direction, momentum) else None
            ),
            "remove_ema20_price_side": (
                ema20_trend_direction if ema20_trend_direction
                and _rsi_confirms(ema20_trend_direction, momentum)
                and _structure_confirms(ema20_trend_direction, structure) else None
            ),
            "remove_ema50_trend_alignment": (
                price_side_direction if price_side_direction
                and _rsi_confirms(price_side_direction, momentum)
                and _structure_confirms(price_side_direction, structure) else None
            ),
            "remove_both_ema_checks": (
                rsi_direction if rsi_direction
                and _structure_confirms(rsi_direction, structure) else None
            ),
        }
        for variant, direction in candidates.items():
            if direction is None:
                continue
            # Keep the same no-cross-boundary rule as the autopsy.
            if i + 1 >= split and i < split:
                continue
            trades[variant].append({
                "symbol": str(payload.get("symbol", "UNKNOWN")),
                "market": str(payload.get("market", "UNKNOWN")).upper(),
                "signal_index": i, "signal_time": rows[i]["time"],
                "direction": direction,
                "outcome": _directional_outcome(direction, entry, expiry),
            })

    summaries = {}
    for variant, items in trades.items():
        dev = [t for t in items if t["signal_index"] + 1 < split]
        holdout = [t for t in items if t["signal_index"] >= split]
        summaries[variant] = {
            "development": summarize(dev),
            "unseen_holdout": summarize(holdout),
            "holdout_by_market": {
                market: summarize([t for t in holdout if t["market"] == market])
                for market in sorted({t["market"] for t in holdout})
            },
            "holdout_by_direction": {
                direction: summarize([t for t in holdout if t["direction"] == direction])
                for direction in ("BUY", "SELL")
            },
            "asset_holdout": {
                symbol: summarize([t for t in holdout if t["symbol"] == symbol])
                for symbol in sorted({t["symbol"] for t in holdout})
            },
        }
    return {
        "symbol": str(payload.get("symbol", "UNKNOWN")),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "candles": len(rows), "split_index": split,
        "variants": summaries,
    }


def run_directory(input_dir: Path) -> dict[str, Any]:
    asset_results, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            asset_results.append(evaluate_asset(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    if not asset_results:
        raise ValueError("No eligible asset histories were processed.")

    aggregate = {}
    for variant in VARIANTS:
        dev, holdout = [], []
        for asset in asset_results:
            # Per-asset variant summaries are already outcome-classified;
            # reconstruct counts by summing their disjoint asset records.
            # The exact signal rows are retained internally during evaluation.
            pass
        # Summaries are recomputed from per-asset metric counts to preserve
        # push exclusion and avoid storing a redundant second trade ledger.
        def combine(split_name: str) -> dict[str, Any]:
            values = [a["variants"][variant][split_name] for a in asset_results]
            wins = sum(x["wins"] for x in values)
            losses = sum(x["losses"] for x in values)
            pushes = sum(x["pushes"] for x in values)
            return summarize_counts(wins, losses, pushes)
        aggregate[variant] = {
            "development": combine("development"),
            "unseen_holdout": combine("unseen_holdout"),
            "holdout_by_market": combine_market(asset_results, variant),
        }

    return {
        "application": "SPECTRA-AI",
        "diagnostic": "production_four_indicator_ablation",
        "source_files": len(list(input_dir.glob("*.json"))),
        "assets_processed": len(asset_results), "assets_rejected": len(rejected),
        "total_candles": sum(a["candles"] for a in asset_results),
        "timeframe": "1m",
        "outcome_horizon": "next 1m candle open to close; directional proxy only",
        "aggregate": aggregate,
        "asset_results": asset_results,
        "rejected_assets": rejected,
        "methodology": {
            "split": "70% chronological development / 30% unseen holdout per asset",
            "same_source_data_and_outcome_proxy": True,
            "one_condition_removed_at_a_time": True,
            "baseline_all_four_is_reference": True,
            "no_threshold_tuning": True,
            "overlapping_signals": "Signals overlap in time; confidence intervals are descriptive, not independent-sample inference.",
            "ablation_definitions": {
                "remove_rsi14": "EMA20/EMA50 stack + confirmed fractal structure.",
                "remove_williams_fractals": "EMA20/EMA50 stack + RSI14 band.",
                "remove_ema20_price_side": "EMA20 above/below EMA50 + RSI14 + fractal structure; ignores price relative to EMA20.",
                "remove_ema50_trend_alignment": "Price above/below EMA20 + RSI14 + fractal structure; ignores EMA20 relative to EMA50.",
                "remove_both_ema_checks": "RSI14 direction band + matching fractal structure; diagnostic only.",
            },
            "scope": "Read-only research; no production strategy changes; no orders.",
        },
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def summarize_counts(wins: int, losses: int, pushes: int) -> dict[str, Any]:
    n = wins + losses
    rate = wins / n if n else None
    interval = None
    if n:
        z = 1.959963984540054
        d = 1 + z*z/n
        center = (rate + z*z/(2*n))/d
        margin = z*math.sqrt(rate*(1-rate)/n + z*z/(4*n*n))/d
        interval = [round(100*(center-margin), 4), round(100*(center+margin), 4)]
    return {
        "signals": wins + losses + pushes, "wins": wins, "losses": losses,
        "pushes": pushes, "decisive": n,
        "win_rate_percent": round(100*rate, 4) if rate is not None else None,
        "wilson_95_percent_descriptive": interval,
        "break_even_payout_percent": round(100*losses/wins, 4) if wins else None,
    }


def combine_market(asset_results: list[dict[str, Any]], variant: str) -> dict[str, Any]:
    result = {}
    markets = sorted({a["market"] for a in asset_results})
    for market in markets:
        values = [a["variants"][variant]["holdout_by_market"].get(market) for a in asset_results]
        values = [x for x in values if x is not None]
        result[market] = summarize_counts(
            sum(x["wins"] for x in values),
            sum(x["losses"] for x in values),
            sum(x["pushes"] for x in values),
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/baseline-ablation/report.json")
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for name, metrics in report["aggregate"].items():
        print(name, "development=", metrics["development"],
              "holdout=", metrics["unseen_holdout"])
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

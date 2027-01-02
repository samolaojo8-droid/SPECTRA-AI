"""Compare immediate, delayed, confirmation and EMA20-pullback entries.

All variants start from the identical production four-indicator signal universe.
The signal direction is frozen at the original signal time. Later entry
conditions only define timing; they do not change the production strategy.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd

from engine.indicators import IndicatorEngine
from scripts.baseline_strategy_autopsy import evaluate_asset, summarize, validate

VARIANTS = ("immediate", "delay_1_bar", "delay_2_bars", "confirmation_candle", "ema20_pullback")


def directional_outcome(direction: str, entry: float, close: float) -> str:
    if entry == close:
        return "PUSH"
    return "WIN" if (close > entry if direction == "BUY" else close < entry) else "LOSS"


def _segment(signal_index: int, outcome_index: int, split: int) -> str | None:
    if signal_index < split:
        return "development" if outcome_index < split else None
    return "unseen_holdout"


def evaluate_asset_timing(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate(payload)
    base = evaluate_asset(payload)
    split = base["split_index"]
    frame = pd.DataFrame(rows)
    ema20 = IndicatorEngine.calculate_ema(frame["close"], 20).to_numpy(dtype=float)
    variants: dict[str, list[dict[str, Any]]] = {name: [] for name in VARIANTS}
    seen_pullback_entries: set[int] = set()

    def add(name: str, signal: dict[str, Any], outcome_index: int, wait_bars: int) -> None:
        i = int(signal["signal_index"])
        segment = _segment(i, outcome_index, split)
        if segment is None or outcome_index >= len(rows):
            return
        variants[name].append({
            "symbol": str(payload.get("symbol", "UNKNOWN")),
            "market": str(payload.get("market", "UNKNOWN")).upper(),
            "signal_index": i, "signal_time": rows[i]["time"],
            "direction": signal["direction"], "outcome_index": outcome_index,
            "wait_bars": wait_bars,
            "outcome": directional_outcome(
                signal["direction"], rows[outcome_index]["open"], rows[outcome_index]["close"]
            ),
        })

    for signal in base["signals"]:
        i = int(signal["signal_index"])
        direction = signal["direction"]
        add("immediate", signal, i + 1, 0)
        add("delay_1_bar", signal, i + 2, 1)
        add("delay_2_bars", signal, i + 3, 2)

        # Confirmation candle: the next candle must close in the signal
        # direction and on the matching side of EMA20; enter one bar later.
        confirmation_index = i + 1
        confirmation_entry = i + 2
        if confirmation_entry < len(rows) and math.isfinite(float(ema20[confirmation_index])):
            confirmation = rows[confirmation_index]
            confirmed = (
                confirmation["close"] > confirmation["open"]
                and confirmation["close"] > float(ema20[confirmation_index])
                if direction == "BUY" else
                confirmation["close"] < confirmation["open"]
                and confirmation["close"] < float(ema20[confirmation_index])
            )
            if confirmed:
                add("confirmation_candle", signal, confirmation_entry, 1)

        # EMA20 pullback: within five candles, require a touch of EMA20 and
        # a close back in the original signal direction. Enter next candle.
        max_touch = min(i + 5, len(rows) - 2)
        if i < split:
            max_touch = min(max_touch, split - 2)
        for touch_index in range(i + 1, max_touch + 1):
            level = float(ema20[touch_index])
            if not math.isfinite(level):
                continue
            candle = rows[touch_index]
            touched_and_rejected = (
                candle["low"] <= level and candle["close"] > level
                and candle["close"] > candle["open"]
                if direction == "BUY" else
                candle["high"] >= level and candle["close"] < level
                and candle["close"] < candle["open"]
            )
            entry_index = touch_index + 1
            if touched_and_rejected and entry_index not in seen_pullback_entries:
                seen_pullback_entries.add(entry_index)
                add("ema20_pullback", signal, entry_index, touch_index - i)
                break

    results = {}
    for name, trades in variants.items():
        dev = [t for t in trades if t["signal_index"] < split]
        holdout = [t for t in trades if t["signal_index"] >= split]
        results[name] = {
            "development": summarize(dev),
            "unseen_holdout": summarize(holdout),
            "holdout_by_market": {
                market: summarize([t for t in holdout if t["market"] == market])
                for market in sorted({t["market"] for t in holdout})
            },
            "mean_wait_bars": round(
                sum(t["wait_bars"] for t in holdout) / len(holdout), 3
            ) if holdout else None,
        }
    return {
        "symbol": str(payload.get("symbol", "UNKNOWN")),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "candles": len(rows), "variants": results,
    }


def _combine(items: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["wins"] for t in items)
    losses = sum(t["losses"] for t in items)
    pushes = sum(t["pushes"] for t in items)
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


def run_directory(input_dir: Path) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            assets.append(evaluate_asset_timing(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    if not assets:
        raise ValueError("No eligible asset histories.")
    aggregate = {}
    for name in VARIANTS:
        aggregate[name] = {}
        for split_name in ("development", "unseen_holdout"):
            aggregate[name][split_name] = _combine([
                asset["variants"][name][split_name] for asset in assets
            ])
        markets = sorted({a["market"] for a in assets})
        aggregate[name]["holdout_by_market"] = {
            market: _combine([
                a["variants"][name]["holdout_by_market"][market]
                for a in assets if market in a["variants"][name]["holdout_by_market"]
            ]) for market in markets
        }
    return {
        "diagnostic": "baseline_signal_entry_timing_and_ema20_pullback",
        "timeframe": "1m",
        "expiration": "1m next-candle open-to-close directional proxy",
        "aggregate": aggregate, "asset_results": assets, "rejected_assets": rejected,
        "methodology": {
            "same_baseline_signal_universe": True,
            "direction_frozen_at_original_signal_time": True,
            "delayed_entries_revalidated": False,
            "confirmation_candle": "Next candle closes in signal direction and on correct side of EMA20; entry at following open.",
            "ema20_pullback": "Within five candles, touch EMA20 and close back in original direction; enter at following open. One entry per asset per entry candle.",
            "development_boundary": "Development outcomes cannot use any candle at or after the 70/30 split.",
            "overlapping_signals": "Baseline signals overlap in time; pullback entries are deduplicated by entry candle.",
            "execution_limits": "OHLC data cannot model broker quote, intrabar fill order, payout, spread, latency or broker settlement. All outcomes are directional proxies.",
            "interpretation": "Timing alternatives are research diagnostics, not production changes.",
        },
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/entry-timing/report.json")
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["aggregate"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

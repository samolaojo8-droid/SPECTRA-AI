"""Compare immediate versus delayed entries on identical baseline signals.

The signal and direction are frozen at time t. Delayed variants do not revalidate
the signal and are not proposed entry rules; they measure signal decay only.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from scripts.baseline_strategy_autopsy import evaluate_asset, summarize, validate


def directional_outcome(direction: str, entry: float, close: float) -> str:
    if entry == close:
        return "PUSH"
    return "WIN" if (close > entry if direction == "BUY" else close < entry) else "LOSS"


def evaluate_asset_timing(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate(payload)
    base = evaluate_asset(payload)
    split = base["split_index"]
    variants = {delay: [] for delay in (0, 1, 2)}
    for signal in base["signals"]:
        i = int(signal["signal_index"])
        direction = signal["direction"]
        for delay in variants:
            outcome_index = i + 1 + delay
            if outcome_index >= len(rows):
                continue
            # A development signal's entry/expiry candle must remain in
            # development; never allow a delayed outcome to cross the split.
            if i < split and outcome_index >= split:
                continue
            variants[delay].append({
                "symbol": str(payload.get("symbol", "UNKNOWN")),
                "market": str(payload.get("market", "UNKNOWN")).upper(),
                "signal_index": i, "signal_time": rows[i]["time"],
                "delay_bars": delay,
                "entry_time": rows[outcome_index]["time"],
                "outcome": directional_outcome(
                    direction, rows[outcome_index]["open"], rows[outcome_index]["close"]
                ),
            })
    results = {}
    for delay, trades in variants.items():
        dev = [t for t in trades if t["signal_index"] < split]
        holdout = [t for t in trades if t["signal_index"] >= split]
        results[str(delay)] = {
            "description": {
                "0": "Immediate next-candle open; production backtest proxy.",
                "1": "Wait one complete candle, then enter next candle open; no revalidation.",
                "2": "Wait two complete candles, then enter next candle open; no revalidation.",
            }[str(delay)],
            "development": summarize(dev),
            "unseen_holdout": summarize(holdout),
            "holdout_by_market": {
                market: summarize([t for t in holdout if t["market"] == market])
                for market in sorted({t["market"] for t in holdout})
            },
        }
    return {
        "symbol": str(payload.get("symbol", "UNKNOWN")),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "candles": len(rows), "variants": results,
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
    for delay in ("0", "1", "2"):
        for split in ("development", "unseen_holdout"):
            values = [a["variants"][delay][split] for a in assets]
            wins = sum(x["wins"] for x in values)
            losses = sum(x["losses"] for x in values)
            pushes = sum(x["pushes"] for x in values)
            n = wins + losses
            rate = wins/n if n else None
            interval = None
            if n:
                z = 1.959963984540054
                d = 1+z*z/n
                center=(rate+z*z/(2*n))/d
                margin=z*((rate*(1-rate)/n+z*z/(4*n*n))**0.5)/d
                interval=[round(100*(center-margin),4),round(100*(center+margin),4)]
            aggregate.setdefault(delay,{})[split]={
                "signals":wins+losses+pushes,"wins":wins,"losses":losses,"pushes":pushes,
                "decisive":n,"win_rate_percent":round(100*rate,4) if rate is not None else None,
                "wilson_95_percent_descriptive":interval,
                "break_even_payout_percent":round(100*losses/wins,4) if wins else None,
            }
    return {
        "diagnostic":"baseline_signal_entry_delay_decay",
        "timeframe":"1m","expiration":"1m directional next-bar open-to-close proxy",
        "aggregate":aggregate,"asset_results":assets,"rejected_assets":rejected,
        "methodology":{
            "same_baseline_signal_universe":True,
            "direction_frozen_at_original_signal_time":True,
            "delayed_entries_revalidated":False,
            "cross_boundary_outcomes_embargoed":True,
            "overlapping_signals":"Signals and outcomes overlap; intervals are descriptive.",
            "interpretation":"This tests whether a baseline signal's directional information persists after waiting. It does not model a pullback fill, broker quote, payout, spread, latency or settlement.",
        },
        "research_only":True,"trading_enabled":False,"orders_placed":False,
    }


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir",required=True)
    parser.add_argument("--output",default="artifacts/entry-timing/report.json")
    args=parser.parse_args()
    report=run_directory(Path(args.input_dir))
    out=Path(args.output);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report["aggregate"],indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())

"""Paired 1m-vs-2m expiry experiment on identical baseline signals."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.baseline_backtest import evaluate_history

PAYOUT_SCENARIOS = (70, 80, 90, 95)


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(row["outcome"] == "WIN" for row in trades)
    losses = sum(row["outcome"] == "LOSS" for row in trades)
    pushes = sum(row["outcome"] == "PUSH" for row in trades)
    decisive = wins + losses
    scenarios = {}
    for payout in PAYOUT_SCENARIOS:
        net_units = wins * payout - losses * 100
        scenarios[str(payout)] = {
            "hypothetical_net_units_per_100_stake": net_units,
            "hypothetical_net_per_decisive_trade_units": round(net_units / decisive, 4) if decisive else None,
            "hypothetical_roi_percent": round(100 * net_units / (decisive * 100), 4) if decisive else None,
        }
    return {
        "signals": len(trades),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "decisive_trades": decisive,
        "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4) if decisive else None,
        "break_even_payout_percent": round(100 * losses / wins, 4) if wins else None,
        "hypothetical_payout_scenarios": scenarios,
    }


def compare_history(payload: dict[str, Any]) -> dict[str, Any]:
    one = evaluate_history(payload, expiration_seconds=60, comparison_horizon_seconds=120)
    two = evaluate_history(payload, expiration_seconds=120, comparison_horizon_seconds=120)
    one_by_time = {row["signal_time"]: row for row in one["trades"]}
    two_by_time = {row["signal_time"]: row for row in two["trades"]}
    if one_by_time.keys() != two_by_time.keys():
        raise ValueError("1m and 2m runs did not evaluate identical signal timestamps.")
    transitions: dict[str, int] = {}
    for timestamp in one_by_time:
        key = f'{one_by_time[timestamp]["outcome"]}_TO_{two_by_time[timestamp]["outcome"]}'
        transitions[key] = transitions.get(key, 0) + 1
    one_summary = summarize(list(one_by_time.values()))
    two_summary = summarize(list(two_by_time.values()))
    return {
        "symbol": one["symbol"],
        "market": one["market"],
        "timeframe": "1m",
        "signals_paired": len(one_by_time),
        "one_minute_expiration": one_summary,
        "two_minute_expiration": two_summary,
        "outcome_transitions_1m_to_2m": dict(sorted(transitions.items())),
        "same_signal_timestamps": True,
    }


def run_comparison(input_dir: Path) -> dict[str, Any]:
    asset_results = []
    rejected = []
    for path in sorted(input_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            asset_results.append(compare_history(payload))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    all_one = []
    all_two = []
    for asset in asset_results:
        # Aggregate the paired per-asset outcomes, preserving the exact same
        # eligible signal timestamps for both expiration horizons.
        # Re-read each report's compact metrics by aggregating counts below.
        pass
    def aggregate(key: str) -> dict[str, Any]:
        counts = {
            field: sum(row[key][field] for row in asset_results)
            for field in ("signals", "wins", "losses", "pushes", "decisive_trades")
        }
        wins, losses, decisive = counts["wins"], counts["losses"], counts["decisive_trades"]
        scenarios = {}
        for payout in PAYOUT_SCENARIOS:
            net = wins * payout - losses * 100
            scenarios[str(payout)] = {
                "hypothetical_net_units_per_100_stake": net,
                "hypothetical_net_per_decisive_trade_units": round(net / decisive, 4) if decisive else None,
                "hypothetical_roi_percent": round(100 * net / (decisive * 100), 4) if decisive else None,
            }
        return {
            **counts,
            "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4) if decisive else None,
            "break_even_payout_percent": round(100 * losses / wins, 4) if wins else None,
            "hypothetical_payout_scenarios": scenarios,
        }
    transitions: dict[str, int] = {}
    for row in asset_results:
        for name, count in row["outcome_transitions_1m_to_2m"].items():
            transitions[name] = transitions.get(name, 0) + count
    return {
        "application": "SPECTRA-AI",
        "experiment": "paired_same_signal_1m_chart_1m_vs_2m_expiration",
        "strategy": "EMA20_EMA50_RSI14_CONFIRMED_WILLIAMS_FRACTALS",
        "assets_processed": len(asset_results),
        "assets_rejected": len(rejected),
        "paired_signal_count": sum(row["signals_paired"] for row in asset_results),
        "one_minute_expiration": aggregate("one_minute_expiration"),
        "two_minute_expiration": aggregate("two_minute_expiration"),
        "outcome_transitions_1m_to_2m": dict(sorted(transitions.items())),
        "asset_results": asset_results,
        "rejected_assets": rejected,
        "payout_scenarios_are_hypothetical": True,
        "historical_payout_used": False,
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "methodology": (
            "Both expirations use the unchanged 1m-chart baseline and identical signal timestamps. "
            "Entry is modeled at the next 1m candle open. The 1m outcome uses that candle close; "
            "the 2m outcome uses the close of the second 1m candle. The final signal is excluded "
            "from both runs unless a full 2m forward horizon exists. No intrabar path, execution "
            "latency, slippage, fees, or historical payout is modeled."
        ),
        "warning": (
            "Exploratory screening only. The 500-candle sample is short, signals overlap, and "
            "cross-asset outcomes are not independent. A positive hypothetical payout scenario "
            "does not establish durable profitability."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/expiration-comparison/report.json")
    args = parser.parse_args()
    report = run_comparison(Path(args.input_dir))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    one = report["one_minute_expiration"]
    two = report["two_minute_expiration"]
    print(f"Assets processed: {report['assets_processed']} | rejected: {report['assets_rejected']}")
    print(f"Paired signals: {report['paired_signal_count']}")
    print(f"1m expiry win rate: {one['win_rate_excluding_pushes_percent']}%")
    print(f"2m expiry win rate: {two['win_rate_excluding_pushes_percent']}%")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

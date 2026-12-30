"""Run the three independent Strategy Research v2 families on one DEMO dataset.

The dataset is fetched once and reused unchanged so strategy comparisons use
identical candles. The script is read-only and never places orders.
"""
import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient
from engine.backtester import Backtester
from research.reporting import ResearchReporter
from research.strategy_v2 import STRATEGY_FAMILIES, build_strategy
from scripts.pocket_option_demo_backtest import fetch_paginated_candles


def parse_args():
    parser = argparse.ArgumentParser(
        description="Compare SPECTRA Strategy Research v2 families on Pocket Option DEMO history."
    )
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--market", choices=("NORMAL", "OTC"), default="NORMAL")
    parser.add_argument("--timeframe", choices=("1m",), default="1m")
    parser.add_argument("--limit", type=int, default=5000)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/strategy-research-v2"))
    parser.add_argument(
        "--payout",
        type=float,
        default=None,
        help="Optional observed net payout ratio (e.g. 0.80). Omit if unknown; expectancy will remain uncomputed.",
    )
    return parser.parse_args()


def validate_environment():
    if not os.getenv("PO_SESSION", "").strip():
        raise RuntimeError("PO_SESSION is not configured.")
    if not os.getenv("PO_UID", "").strip().isdigit():
        raise RuntimeError("PO_UID is missing or invalid.")
    if os.getenv("PO_IS_DEMO") != "1":
        raise RuntimeError("Refusing to run: PO_IS_DEMO must equal 1.")


def expectancy_by_expiration(records, payout):
    """Return net units per decisive outcome; no payout is assumed."""
    grouped = {}
    for row in records:
        if row.get("status") != "EVALUATED" or row.get("result") not in ("WIN", "LOSS"):
            continue
        group = grouped.setdefault(row["expiration"], {"wins": 0, "losses": 0})
        group["wins" if row["result"] == "WIN" else "losses"] += 1
    result = {}
    for expiry, counts in sorted(grouped.items()):
        decisive = counts["wins"] + counts["losses"]
        result[expiry] = {
            **counts,
            "decisive": decisive,
            "win_rate_percent": round(100 * counts["wins"] / decisive, 2) if decisive else None,
            "payout_assumption": payout,
            "expectancy_per_unit_risk": (
                round((counts["wins"] * payout - counts["losses"]) / decisive, 5)
                if decisive and payout is not None else None
            ),
        }
    return result


async def main():
    args = parse_args()
    validate_environment()
    if not 100 <= args.limit <= 5000:
        raise ValueError("--limit must be between 100 and 5000.")
    if args.payout is not None and not 0 < args.payout <= 1:
        raise ValueError("--payout must be greater than 0 and no more than 1.")

    print("SPECTRA STRATEGY RESEARCH V2")
    print("Account mode: DEMO | Trading enabled: false | Execution: disabled")
    print(f"Fetching one shared dataset: {args.symbol} / {args.market} / {args.timeframe}")
    client = MarketDataClient(timeout=120)
    source = await fetch_paginated_candles(
        client, args.symbol, args.market, args.timeframe, args.limit
    )
    gaps = source["gaps"]
    if gaps["runs"] or gaps["missingBars"]:
        raise RuntimeError(
            f"Dataset rejected: {gaps['runs']} gap runs, {gaps['missingBars']} missing bars."
        )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    with (args.output_dir / "shared_source_data.json").open("w", encoding="utf-8") as file:
        json.dump({
            "provider": "pocket-option",
            "account_mode": "DEMO",
            "research_only": True,
            "trading_enabled": False,
            "symbol": args.symbol.upper(),
            "market": args.market,
            "timeframe": args.timeframe,
            "candles": source["candles"],
            "pages_fetched": source["pages_fetched"],
            "gaps": gaps,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }, file, indent=2)

    print(f"Shared candles: {len(source['candles'])}; pages: {source['pages_fetched']}")
    results = {}
    for name in STRATEGY_FAMILIES:
        print(f"\nRunning family: {name}")
        tester = Backtester(minimum_history=60, minimum_score=80)
        tester.strategy = build_strategy(name)
        outcome = tester.run(
            candles=source["candles"],
            symbol=args.symbol.upper(),
            market=args.market,
            timeframe_seconds=60,
        )
        expectancy = expectancy_by_expiration(outcome["results"], args.payout)
        metadata = {
            "experiment": "SPECTRA Strategy Research v2",
            "strategy_family": name,
            "provider": "pocket-option",
            "account_mode": "DEMO",
            "research_only": True,
            "trading_enabled": False,
            "symbol": args.symbol.upper(),
            "market": args.market,
            "timeframe": args.timeframe,
            "candles": len(source["candles"]),
            "dataset_reused_across_families": True,
            "dataset_pages": source["pages_fetched"],
            "data_gaps": gaps,
            "minimum_score": 80,
            "payout_assumption": args.payout,
            "expectancy_by_expiration": expectancy,
            "limitations": [
                "This is historical research, not live forward validation.",
                "Expectancy is not calculated unless an observed payout ratio is supplied.",
                "One-minute candles cannot reliably evaluate 30-second expiry.",
                "Nearby signals and multiple expirations are not independent observations.",
                "No strategy is declared profitable by this experiment alone.",
            ],
        }
        reporter = ResearchReporter(
            output_dir=str(args.output_dir / "reports" / name),
            minimum_trades=100,
        )
        report = reporter.generate(
            records=outcome["results"],
            experiment_name=f"strategy_v2_{name}_{args.symbol}_{args.market}",
            metadata=metadata,
        )
        results[name] = {
            "signals_generated": outcome["signals_generated"],
            "outcome_records": report["total_records"],
            "validation_by_expiration": report["validation"]["by_expiration"],
            "expectancy_by_expiration": expectancy,
            "json_report": report["json_file"],
            "csv_report": report["csv_file"],
        }
        print("Signals:", outcome["signals_generated"])
        print("Outcome records:", report["total_records"])
        print("Validation:", report["validation"]["by_expiration"])
        print("Expectancy:", expectancy)

    summary = {
        "research_only": True,
        "trading_enabled": False,
        "account_mode": "DEMO",
        "symbol": args.symbol.upper(),
        "market": args.market,
        "timeframe": args.timeframe,
        "candles": len(source["candles"]),
        "payout_assumption": args.payout,
        "families": results,
        "conclusion": "EXPLORATORY_ONLY_NOT_A_PROFITABILITY_CLAIM",
    }
    summary_path = args.output_dir / "comparison_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\nRESEARCH V2 COMPLETE")
    print("Comparison summary:", summary_path)
    print("No orders were placed.")


if __name__ == "__main__":
    asyncio.run(main())

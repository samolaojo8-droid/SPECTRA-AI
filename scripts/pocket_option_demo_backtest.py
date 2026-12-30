"""Run a read-only Pocket Option DEMO historical backtest.

This script fetches a contiguous candle sample through MarketDataClient,
runs the existing Backtester, and writes reproducible research artifacts.
It never imports or calls order/execution APIs.
"""
import argparse
import asyncio
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

# Ensure project-root packages resolve when this file is run from scripts/.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient
from engine.backtester import Backtester
from research.reporting import ResearchReporter


def parse_args():
    parser = argparse.ArgumentParser(
        description="Pocket Option DEMO historical signal-quality research."
    )
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--market", choices=("OTC", "NORMAL"), default="OTC")
    parser.add_argument("--timeframe", choices=("1m",), default="1m")
    parser.add_argument("--limit", type=int, default=5000)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/demo-backtest"))
    return parser.parse_args()


def validate_demo_environment():
    if not os.getenv("PO_SESSION", "").strip():
        raise RuntimeError("PO_SESSION is not configured.")
    if not os.getenv("PO_UID", "").strip().isdigit():
        raise RuntimeError("PO_UID is missing or invalid.")
    if os.getenv("PO_IS_DEMO") != "1":
        raise RuntimeError("Refusing to run: PO_IS_DEMO must equal 1.")


def write_candles(path, candles):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["time", "open", "high", "low", "close", "volume"]
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(candles)


async def main():
    args = parse_args()
    validate_demo_environment()

    if not 100 <= args.limit <= 5000:
        raise ValueError("--limit must be between 100 and 5000.")

    print("SPECTRA-AI DEMO HISTORICAL BACKTEST")
    print("Provider: Pocket Option")
    print("Account mode: DEMO")
    print("Market:", args.market)
    print("Symbol:", args.symbol)
    print("Timeframe:", args.timeframe)
    print("Requested candles:", args.limit)
    print("Execution: DISABLED / MANUAL_ONLY")

    market_data = await MarketDataClient(timeout=120).get_candles(
        symbol=args.symbol,
        market=args.market,
        timeframe=args.timeframe,
        limit=args.limit,
    )

    if market_data.get("status") != "SUCCESS":
        raise RuntimeError("Historical data request did not succeed.")
    if market_data.get("provider") != "pocket-option":
        raise RuntimeError("Unexpected historical data provider.")
    if market_data.get("timeframe_seconds") != 60:
        raise RuntimeError("This research run expects one-minute candles.")

    candles = market_data.get("candles")
    if not isinstance(candles, list) or len(candles) < 100:
        raise RuntimeError("At least 100 valid candles are required.")

    gaps = market_data.get("gaps") or {}
    if gaps.get("runs", 0) or gaps.get("missingBars", 0):
        raise RuntimeError(
            "Historical sample contains gaps; refusing to backtest "
            f"({gaps.get('runs')} gap runs, {gaps.get('missingBars')} missing bars)."
        )

    timestamp_bytes = json.dumps(
        candles, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    dataset_sha256 = hashlib.sha256(timestamp_bytes).hexdigest()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_candles(args.output_dir / "candles.csv", candles)

    with (args.output_dir / "source_data.json").open(
        "w", encoding="utf-8"
    ) as file:
        json.dump(market_data, file, indent=2)

    print("Historical candles received:", len(candles))
    print("Data gaps:", gaps)
    print("Dataset SHA256:", dataset_sha256)
    print("Running historical walk-forward backtest...")

    backtester = Backtester(minimum_history=60, minimum_score=80)
    result = backtester.run(
        candles=candles,
        symbol=args.symbol.upper(),
        market=args.market,
        timeframe_seconds=market_data["timeframe_seconds"],
    )

    records = result["results"]
    for record in records:
        record["timeframe"] = args.timeframe

    metadata = {
        "provider": "pocket-option",
        "account_mode": "DEMO",
        "research_only": True,
        "trading_enabled": False,
        "execution": "MANUAL_ONLY",
        "symbol": args.symbol.upper(),
        "provider_symbol": market_data["provider_symbol"],
        "market": args.market,
        "timeframe": args.timeframe,
        "timeframe_seconds": market_data["timeframe_seconds"],
        "candles_received": len(candles),
        "dataset_sha256": dataset_sha256,
        "data_gaps": gaps,
        "minimum_signal_score": 80,
        "minimum_history": 60,
        "backtest_method": "walk-forward; indicators and strategy see only candles available at each decision",
        "entry_assumption": "next candle open",
        "expiry_assumption": "exact candle close; no interpolation",
        "limitations": [
            "Historical candle backtest is not a live forward test.",
            "Binary-option payout, spread, execution latency and settlement rules are not modelled.",
            "A 30-second expiry cannot be evaluated reliably from one-minute candles and is expected to be unavailable.",
            "The statistical confidence interval does not correct for strategy selection or market-regime bias.",
        ],
    }

    reporter = ResearchReporter(
        output_dir=str(args.output_dir / "reports"),
        minimum_trades=100,
    )
    report = reporter.generate(
        records=records,
        experiment_name=f"pocket_option_demo_{args.symbol}_{args.market}_{args.timeframe}",
        metadata=metadata,
    )

    print("BACKTEST COMPLETE")
    print("Candles tested:", result["candles_tested"])
    print("Signals generated:", result["signals_generated"])
    print("Outcome records:", report["total_records"])
    print("Research validation:", report["validation"]["status"])
    print("Decisive sample size:", report["validation"]["sample_size"])
    print("Minimum sample required:", report["validation"]["minimum_required"])
    print("Win rate:", report["validation"]["win_rate_percent"])
    print("95% Wilson interval:", report["validation"]["confidence_interval_95"])
    print("Report JSON:", report["json_file"])
    print("Report CSV:", report["csv_file"])
    print("Raw candles:", args.output_dir / "candles.csv")
    print("Research only: true")
    print("Trading enabled: false")
    print("No orders were placed.")


if __name__ == "__main__":
    asyncio.run(main())

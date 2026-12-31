"""Run a read-only Pocket Option DEMO historical backtest.

Historical data is paginated because Pocket Option may return fewer candles
than requested in a single history response. No order/execution API is used.
"""
import argparse
import asyncio
import csv
import hashlib
import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient
from engine.backtester import Backtester
from engine.seven_component_strategy import SevenComponentStrategyEngine
from research.validation import ResearchValidator
from research.reporting import ResearchReporter
from research.trade_autopsy import TradeAutopsy
from research.strategy_experiments import StrategyExperimentEngine


def parse_args():
    parser = argparse.ArgumentParser(
        description="Pocket Option DEMO historical signal-quality research."
    )
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--market", choices=("OTC", "NORMAL"), default="NORMAL")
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


async def fetch_paginated_candles(
    client, symbol, market, timeframe, limit,
    max_request_attempts=4, retry_base_seconds=2,
):
    """Fetch older pages until the requested count is reached.

    The SDK's history endpoint can cap a single response (the previous run
    returned 150 of 5,000 requested candles). The 'before' cursor moves to
    just before the oldest candle in each page. Repeated/non-advancing pages
    are rejected rather than silently backtesting a partial sample.
    """
    collected = {}
    cursor = None
    page_number = 0
    max_pages = min(100, (limit + 49) // 50 + 2)

    while len(collected) < limit and page_number < max_pages:
        remaining = limit - len(collected)
        page_number += 1
        print(
            f"Fetching historical page {page_number}; "
            f"need {remaining} more candles..."
        )

        # Pocket Option's DEMO Socket.IO endpoint can intermittently return
        # HTTP 500 during the WebSocket handshake. Each SDK request creates
        # and closes its own connection, so retry the same page/cursor with a
        # fresh connection. Do not advance pagination until a page succeeds.
        for attempt in range(1, max_request_attempts + 1):
            try:
                response = await client.get_candles(
                    symbol=symbol,
                    market=market,
                    timeframe=timeframe,
                    limit=remaining,
                    before=cursor,
                )
                break
            except Exception as exc:
                retryable = isinstance(
                    exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)
                ) or any(
                    marker in str(exc).lower()
                    for marker in (
                        "connectionerror",
                        "connection error",
                        "timed out",
                        "timeout",
                        "500",
                        "server error",
                    )
                )
                if not retryable or attempt >= max_request_attempts:
                    raise
                delay = retry_base_seconds * (2 ** (attempt - 1))
                print(
                    f"Page {page_number} request failed "
                    f"({type(exc).__name__}); retry "
                    f"{attempt}/{max_request_attempts - 1} in {delay}s."
                )
                await asyncio.sleep(delay)
        if response.get("status") != "SUCCESS":
            raise RuntimeError(f"Historical page {page_number} did not succeed.")
        if response.get("provider") != "pocket-option":
            raise RuntimeError("Unexpected historical data provider.")

        page = response.get("candles")
        if not isinstance(page, list) or not page:
            break

        new_rows = 0
        for candle in page:
            timestamp = int(candle["time"])
            if cursor is None or timestamp < cursor + 1:
                if timestamp not in collected:
                    collected[timestamp] = candle
                    new_rows += 1

        oldest_page_time = min(int(row["time"]) for row in page)
        print(
            f"Page {page_number}: received {len(page)}, "
            f"new {new_rows}, unique total {len(collected)}."
        )

        if new_rows == 0:
            print("Pagination stopped: provider returned no older unseen candles.")
            break

        next_cursor = oldest_page_time - 1
        if cursor is not None and next_cursor >= cursor:
            raise RuntimeError("Historical pagination cursor did not move backwards.")
        cursor = next_cursor

    candles = sorted(collected.values(), key=lambda row: int(row["time"]))
    if len(candles) < limit:
        raise RuntimeError(
            f"Historical sample incomplete: requested {limit}, received "
            f"{len(candles)} unique candles across {page_number} pages. "
            "Refusing to run a smaller backtest."
        )

    # Keep exactly the most recent requested sample, in ascending time order.
    candles = candles[-limit:]
    gaps = client._detect_gaps(candles, 60)
    return {
        "status": "SUCCESS",
        "provider": "pocket-option",
        "symbol": symbol.upper(),
        "market": market,
        "timeframe": timeframe,
        "timeframe_seconds": 60,
        "count": len(candles),
        "candles": candles,
        "gaps": gaps,
        "pages_fetched": page_number,
    }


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

    market_client = MarketDataClient(timeout=120)
    market_data = await fetch_paginated_candles(
        client=market_client,
        symbol=args.symbol,
        market=args.market,
        timeframe=args.timeframe,
        limit=args.limit,
    )

    candles = market_data["candles"]
    gaps = market_data["gaps"]
    if gaps["runs"] or gaps["missingBars"]:
        raise RuntimeError(
            "Combined historical sample contains gaps; refusing to backtest "
            f"({gaps['runs']} gap runs, {gaps['missingBars']} missing bars)."
        )

    timestamp_bytes = json.dumps(
        candles, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    dataset_sha256 = hashlib.sha256(timestamp_bytes).hexdigest()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_candles(args.output_dir / "candles.csv", candles)

    market_data.update({
        "retrieved_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
        "dataset_sha256": dataset_sha256,
        "execution": "MANUAL_ONLY",
    })
    with (args.output_dir / "source_data.json").open(
        "w", encoding="utf-8"
    ) as file:
        json.dump(market_data, file, indent=2)

    print("Historical candles received:", len(candles))
    print("Historical pages fetched:", market_data["pages_fetched"])
    print("Data gaps:", gaps)
    print("Dataset SHA256:", dataset_sha256)
    print("Running historical walk-forward backtest...")

    # Calculate the three additional indicators for diagnostics while keeping
    # the original StrategyEngine and its four-component signal rules intact.
    # This supplies point-in-time inputs for the controlled ablation matrix.
    backtester = Backtester(
        minimum_history=60,
        minimum_score=80,
        extended_indicators=True,
    )
    result = backtester.run(
        candles=candles,
        symbol=args.symbol.upper(),
        market=args.market,
        timeframe_seconds=market_data["timeframe_seconds"],
    )

    # Run the seven-component candidate on the exact same historical dataset.
    # This is a diagnostic screen only; it cannot replace the production baseline.
    seven_component_backtester = Backtester(
        minimum_history=60,
        minimum_score=100,
        strategy_engine=SevenComponentStrategyEngine(),
        extended_indicators=True,
    )
    seven_component_result = seven_component_backtester.run(
        candles=candles,
        symbol=args.symbol.upper(),
        market=args.market,
        timeframe_seconds=market_data["timeframe_seconds"],
    )

    def summarize_variant(backtest_result):
        stats = backtest_result["statistics"].get("expirations", {}).get("1m", {})
        wins = int(stats.get("wins", 0))
        losses = int(stats.get("losses", 0))
        decisive = wins + losses
        rate = (wins / decisive * 100) if decisive else None
        return {
            "signals_generated": backtest_result["signals_generated"],
            "outcome_records": stats.get("total", 0),
            "wins": wins,
            "losses": losses,
            "pushes": int(stats.get("pushes", 0)),
            "decisive": decisive,
            "win_rate_percent": round(rate, 2) if rate is not None else None,
            "confidence_interval_95": ResearchValidator.wilson_interval(wins, losses),
        }

    baseline_comparison = summarize_variant(result)
    seven_comparison = summarize_variant(seven_component_result)
    enough_for_screen = (
        baseline_comparison["decisive"] >= 30
        and seven_comparison["decisive"] >= 30
    )
    comparison = {
        "application": "SPECTRA-AI",
        "report_type": "FOUR_VS_SEVEN_COMPONENT_HISTORICAL_SCREEN",
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
        "symbol": args.symbol.upper(),
        "market": args.market,
        "timeframe": args.timeframe,
        "dataset_sha256": dataset_sha256,
        "baseline_four_component": baseline_comparison,
        "candidate_seven_component": seven_comparison,
        "win_rate_delta_percentage_points": (
            round(
                seven_comparison["win_rate_percent"] - baseline_comparison["win_rate_percent"],
                2,
            )
            if enough_for_screen
            and baseline_comparison["win_rate_percent"] is not None
            and seven_comparison["win_rate_percent"] is not None
            else None
        ),
        "signal_retention_percent": (
            round(seven_comparison["signals_generated"] / baseline_comparison["signals_generated"] * 100, 2)
            if baseline_comparison["signals_generated"] else None
        ),
        "minimum_sample_met": enough_for_screen,
        "evidence_status": "DESCRIPTIVE_HISTORICAL_SCREEN_ONLY" if enough_for_screen else "INSUFFICIENT_DECISIVE_SAMPLE",
        "research_only": True,
        "baseline_strategy_modified": False,
        "production_enabled": False,
        "trading_enabled": False,
        "decision": "DO_NOT_ADOPT_FROM_HISTORICAL_SCREEN; require separate forward validation.",
    }
    with (args.output_dir / "seven_component_comparison.json").open("w", encoding="utf-8") as file:
        json.dump(comparison, file, indent=2, ensure_ascii=False)
    with (args.output_dir / "seven_component_candidate_records.json").open("w", encoding="utf-8") as file:
        json.dump(seven_component_result["results"], file, indent=2, ensure_ascii=False)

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
        "market": args.market,
        "timeframe": args.timeframe,
        "timeframe_seconds": market_data["timeframe_seconds"],
        "candles_requested": args.limit,
        "candles_received": len(candles),
        "pages_fetched": market_data["pages_fetched"],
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
            "A 30-second expiry cannot be evaluated reliably from one-minute candles.",
            "The statistical confidence interval does not correct for strategy selection or market-regime bias.",
            "Outcomes across different expirations from one signal are not independent observations.",
        ],
    }

    reporter = ResearchReporter(
        output_dir=str(args.output_dir / "reports"),
        minimum_trades=100,
    )
    autopsy = TradeAutopsy(minimum_group_sample=30).generate(records)
    autopsy_path = args.output_dir / "trade_autopsy.json"
    with autopsy_path.open("w", encoding="utf-8") as file:
        json.dump(autopsy, file, indent=2, ensure_ascii=False)

    experiments = StrategyExperimentEngine(
        train_fraction=0.60,
        minimum_decisive=30,
        expiry_seconds=market_data["timeframe_seconds"],
    ).generate(records)
    experiments_path = args.output_dir / "strategy_experiments.json"
    with experiments_path.open("w", encoding="utf-8") as file:
        json.dump(experiments, file, indent=2, ensure_ascii=False)

    report = reporter.generate(
        records=records,
        experiment_name=f"pocket_option_demo_{args.symbol}_{args.market}_{args.timeframe}",
        metadata=metadata,
    )

    print("BACKTEST COMPLETE")
    print("Candles tested:", result["candles_tested"])
    print("Signals generated:", result["signals_generated"])
    print("Seven-component candidate signals:", seven_component_result["signals_generated"])
    print("Seven-component comparison:", args.output_dir / "seven_component_comparison.json")
    print("Outcome records:", report["total_records"])
    print("Research validation:", report["validation"]["status"])
    print("Decisive sample size:", report["validation"]["sample_size"])
    print("Minimum sample required:", report["validation"]["minimum_required"])
    print("Win rate:", report["validation"]["win_rate_percent"])
    print("95% Wilson interval:", report["validation"]["confidence_interval_95"])
    print("Report JSON:", report["json_file"])
    print("Report CSV:", report["csv_file"])
    print("Trade Autopsy:", autopsy_path)
    print("Autopsy decisive trades:", autopsy["summary"]["decisive_trades"])
    print("Autopsy win rate:", autopsy["summary"]["win_rate_percent"])
    print("Strategy experiments:", experiments_path)
    print("Ablation variants (including baseline):", len(experiments["experiments"]))
    print("Experiment candidates:", len(experiments["experiments"]) - 1)
    print("Experiment decision:", experiments["decision"])
    print("Raw candles:", args.output_dir / "candles.csv")
    print("Research only: true")
    print("Trading enabled: false")
    print("No orders were placed.")


if __name__ == "__main__":
    asyncio.run(main())

"""Collect new Pocket Option DEMO candles and validate SPECTRA forward-only.

No order, trade, or execution endpoints are imported or called.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient, MarketDataError
from engine.backtester import Backtester
from engine.seven_component_strategy import SevenComponentStrategyEngine
from research.forward_validation import ForwardValidationEngine
from research.demo_observation_ledger import build_observation_ledger, write_observation_ledger


def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect new Pocket Option DEMO candles for forward-only research."
    )
    parser.add_argument("--symbol", default="EURUSD")
    parser.add_argument("--market", choices=("NORMAL", "OTC"), default="NORMAL")
    parser.add_argument("--duration-minutes", type=int, default=60)
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/forward-validation"))
    return parser.parse_args()


def validate_environment():
    if not os.getenv("PO_SESSION", "").strip():
        raise RuntimeError("PO_SESSION is not configured.")
    if not os.getenv("PO_UID", "").strip().isdigit():
        raise RuntimeError("PO_UID is missing or invalid.")
    if os.getenv("PO_IS_DEMO") != "1":
        raise RuntimeError("Refusing to run: PO_IS_DEMO must equal 1.")


def write_candles(path: Path, candles: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["time", "open", "high", "low", "close", "volume"]
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(candles)


async def fetch_snapshot(client, symbol, market, attempts=3):
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            response = await client.get_candles(
                symbol=symbol,
                market=market,
                timeframe="1m",
                limit=300,
            )
            if response.get("status") != "SUCCESS" or response.get("provider") != "pocket-option":
                raise RuntimeError("Unexpected Pocket Option candle response.")
            return response
        except Exception as exc:
            last_error = exc
            retryable = isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError, MarketDataError)) and any(
                marker in str(exc).lower()
                for marker in ("connection", "timeout", "timed out", "500", "server")
            )
            if not retryable or attempt == attempts:
                raise
            delay = 5 * attempt
            print(f"Snapshot request failed ({type(exc).__name__}); retrying in {delay}s.")
            await asyncio.sleep(delay)
    raise RuntimeError("Unable to retrieve Pocket Option DEMO candles.") from last_error


def completed_candles(response, now_epoch: int, safety_lag_seconds: int = 3):
    """A 1m candle is accepted only after its full minute plus safety lag."""
    return [
        dict(row)
        for row in response.get("candles", [])
        if int(row["time"]) + 60 <= now_epoch - safety_lag_seconds
    ]


def append_new_candles(existing: list[dict], incoming: list[dict]) -> int:
    if not existing:
        raise ValueError("Warm-up candle history is empty.")
    last_time = int(existing[-1]["time"])
    added = 0
    for row in sorted(incoming, key=lambda item: int(item["time"])):
        timestamp = int(row["time"])
        if timestamp <= last_time:
            continue
        if timestamp != last_time + 60:
            raise RuntimeError(
                f"Forward data gap detected: expected candle {last_time + 60}, received {timestamp}. "
                "This collection is invalid and must not be used for validation."
            )
        existing.append(row)
        last_time = timestamp
        added += 1
    return added


async def collect_forward_candles(
    client,
    symbol: str,
    market: str,
    duration_minutes: int,
    *,
    clock=time.time,
    sleep=asyncio.sleep,
):
    """Collect 120 closed warm-up candles plus a future window and one outcome bar."""
    initial = await fetch_snapshot(client, symbol, market)
    now = int(clock())
    closed = completed_candles(initial, now)
    if len(closed) < 120:
        raise RuntimeError(
            f"Insufficient closed warm-up history: need 120, received {len(closed)}."
        )
    warmup = sorted(closed, key=lambda row: int(row["time"]))[-120:]
    gaps = MarketDataClient._detect_gaps(warmup, 60)
    if gaps["runs"] or gaps["missingBars"]:
        raise RuntimeError("Warm-up history contains gaps; refusing forward validation.")

    candles = list(warmup)
    warmup_last_time = int(warmup[-1]["time"])
    forward_start_time = warmup_last_time + 120
    target_future_candles = duration_minutes + 1
    deadline = clock() + duration_minutes * 60 + 15 * 60

    print("Warm-up candles:", len(warmup))
    print("Forward window starts:", datetime.fromtimestamp(forward_start_time, timezone.utc).isoformat())
    print("Future candles required (including final outcome candle):", target_future_candles)

    while len(candles) - len(warmup) < target_future_candles:
        if clock() > deadline:
            raise TimeoutError("Forward collection deadline reached before the required candles arrived.")

        last_time = int(candles[-1]["time"])
        expected_close = last_time + 120 + 3
        wait_seconds = expected_close - clock()
        if wait_seconds > 0:
            await sleep(min(wait_seconds, 60))

        response = await fetch_snapshot(client, symbol, market)
        closed_now = completed_candles(response, int(clock()))
        added = append_new_candles(candles, closed_now)
        if added:
            print(
                f"Collected {added} new completed candle(s); "
                f"forward total {len(candles) - len(warmup)}/{target_future_candles}."
            )
        else:
            await sleep(5)

    forward = candles[len(warmup):]
    all_gaps = MarketDataClient._detect_gaps(candles, 60)
    if all_gaps["runs"] or all_gaps["missingBars"]:
        raise RuntimeError("Combined forward dataset contains gaps.")

    return {
        "candles": candles,
        "warmup_candles": len(warmup),
        "forward_candles": len(forward),
        "forward_start_time": forward_start_time,
        "forward_end_time": int(forward[-1]["time"]),
        "data_gaps": all_gaps,
    }


async def main():
    args = parse_args()
    validate_environment()
    if not 30 <= args.duration_minutes <= 300:
        raise ValueError("--duration-minutes must be between 30 and 300.")

    print("SPECTRA-AI FORWARD RESEARCH VALIDATION")
    print("Provider: Pocket Option")
    print("Account mode: DEMO")
    print("Symbol:", args.symbol.upper())
    print("Market:", args.market)
    print("Timeframe: 1m")
    print("Requested forward duration (minutes):", args.duration_minutes)
    print("Execution: DISABLED; no orders can be placed")

    client = MarketDataClient(timeout=45)
    collection = await collect_forward_candles(
        client,
        args.symbol.upper(),
        args.market,
        args.duration_minutes,
    )
    candles = collection["candles"]

    canonical = json.dumps(candles, sort_keys=True, separators=(",", ":")).encode("utf-8")
    dataset_sha256 = hashlib.sha256(canonical).hexdigest()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_candles(args.output_dir / "forward_candles.csv", candles)

    backtester = Backtester(minimum_history=60, minimum_score=100, extended_indicators=True)
    backtest = backtester.run(
        candles=candles,
        symbol=args.symbol.upper(),
        market=args.market,
        timeframe_seconds=60,
    )

    # Evaluate the seven-component candidate on the exact same candles.
    # This remains a separate research-only run; it cannot change the baseline.
    seven_component_backtester = Backtester(
        minimum_history=60,
        minimum_score=100,
        strategy_engine=SevenComponentStrategyEngine(),
        extended_indicators=True,
    )
    seven_component_backtest = seven_component_backtester.run(
        candles=candles,
        symbol=args.symbol.upper(),
        market=args.market,
        timeframe_seconds=60,
    )

    ledger_entries = build_observation_ledger(
        backtest["results"],
        symbol=args.symbol,
        market=args.market,
        timeframe_seconds=60,
        expiry_seconds=60,
        dataset_sha256=dataset_sha256,
    )
    write_observation_ledger(args.output_dir / "demo_observation_ledger.jsonl", ledger_entries)

    validation = ForwardValidationEngine(
        minimum_decisive=30,
        full_validation_minimum=100,
        expiry_seconds=60,
    ).generate(
        backtest["results"],
        symbol=args.symbol,
        market=args.market,
        timeframe="1m",
        dataset_sha256=dataset_sha256,
        forward_start_time=collection["forward_start_time"],
        forward_end_time=collection["forward_end_time"],
        warmup_candles=collection["warmup_candles"],
        forward_candles=collection["forward_candles"],
        candidate_records=seven_component_backtest["results"],
    )

    metadata = {
        "provider": "pocket-option",
        "account_mode": "DEMO",
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "symbol": args.symbol.upper(),
        "market": args.market,
        "timeframe": "1m",
        "baseline_strategy": {
            "name": "original_four_indicator_confluence",
            "ema20": "price must be above EMA20 for BUY or below EMA20 for SELL",
            "ema50": "EMA20 must be above EMA50 for BUY or below EMA50 for SELL",
            "rsi14": "BUY 52-65; SELL 35-48",
            "williams_fractals": "confirmed five-candle structure; two right-side candles required",
            "qualification": "all four checks pass; score exactly 100",
            "timeframe": "1m",
            "expiration": "1m",
        },
        "outcome_method": "OHLC_PROXY_NOT_VERIFIED_PLATFORM_SETTLEMENT; entry next candle open and exit expiry candle close",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "dataset_sha256": dataset_sha256,
        **collection,
        "limitations": [
            "This is a forward observation window, not a guarantee of future performance.",
            "The four-component baseline remains unchanged. ADX/Bollinger filters are diagnostic-only comparisons against matched baseline signals; the seven-component candidate is also reported separately.",
            "Only completed one-minute candles are accepted; any data gap invalidates the run.",
            "The final extra candle is collected so the last eligible signal can reach its one-minute outcome.",
            "Actual payout is not retrieved or modelled; break-even values are reference scenarios only.",
            "Outcomes are OHLC candle proxies, not verified Pocket Option demo trade settlements.",
            "The forward baseline backtester requires score 100; the production four-check StrategyEngine emits BUY/SELL only when all four checks pass.",
            "Wilson intervals do not correct for temporal dependence or repeated research decisions.",
        ],
    }
    with (args.output_dir / "collection_metadata.json").open("w", encoding="utf-8") as file:
        json.dump(metadata, file, indent=2)
    with (args.output_dir / "forward_validation.json").open("w", encoding="utf-8") as file:
        json.dump(validation, file, indent=2, ensure_ascii=False)

    print("FORWARD COLLECTION COMPLETE")
    print("Warm-up candles:", collection["warmup_candles"])
    print("New forward candles:", collection["forward_candles"])
    print("Dataset SHA256:", dataset_sha256)
    print("Forward baseline outcomes:", validation["baseline"]["records"])
    print("Decisive outcomes:", validation["baseline"]["decisive"])
    print("Win rate:", validation["baseline"]["win_rate_percent"])
    print("95% Wilson interval:", validation["baseline"]["confidence_interval_95"])
    print("Seven-component candidate decisive outcomes:", validation["seven_component_candidate"]["statistics"]["decisive"])
    print("Seven-component candidate win rate:", validation["seven_component_candidate"]["statistics"]["win_rate_percent"])
    print("Forward validation report:", args.output_dir / "forward_validation.json")
    print("Forward candles:", args.output_dir / "forward_candles.csv")
    print("DEMO observation ledger entries:", len(ledger_entries))
    print("DEMO observation ledger:", args.output_dir / "demo_observation_ledger.jsonl")
    print("Decision:", validation["decision"])
    print("Research only: true")
    print("Trading enabled: false")
    print("No orders were placed.")


if __name__ == "__main__":
    asyncio.run(main())

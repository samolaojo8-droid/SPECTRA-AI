#!/usr/bin/env python3
"""
SPECTRA-AI Pocket Option Demo Tick-to-Candle Engine.

Input:
    artifacts/ticks/pocket_option_ticks.csv

Outputs:
    artifacts/candles/pocket_option_candles.csv
    artifacts/candles/data_quality_report.json

Research only. No trading or order execution.
"""

import csv
import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

INPUT_FILE = Path("artifacts/ticks/pocket_option_ticks.csv")
OUTPUT_DIR = Path("artifacts/candles")

TIMEFRAMES = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
}

TIMESTAMP_TOLERANCE_SECONDS = 1.5

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger("SPECTRA-CANDLE-ENGINE")


def parse_utc(value):
    """Parse ISO-8601 timestamp and normalize to UTC."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))

    if parsed.tzinfo is None:
        raise ValueError("Timestamp has no timezone information")

    return parsed.astimezone(timezone.utc)


def utc_string(timestamp):
    """Convert Unix timestamp to ISO-8601 UTC."""
    return datetime.fromtimestamp(
        timestamp,
        timezone.utc,
    ).isoformat()


def load_ticks(path):
    """Load and validate raw tick data."""

    if not path.exists():
        raise FileNotFoundError(f"Tick file not found: {path}")

    ticks = []
    invalid_rows = []
    timestamp_mismatches = []
    duplicates = []
    out_of_order = []

    seen = set()
    last_timestamp_by_asset = {}

    with path.open(
        "r",
        newline="",
        encoding="utf-8-sig",
    ) as file:

        reader = csv.DictReader(file)

        required = {
            "asset",
            "timestamp",
            "timestamp_utc",
            "price",
        }

        if not reader.fieldnames or not required.issubset(
            set(reader.fieldnames)
        ):
            raise ValueError(
                f"CSV must contain: {sorted(required)}"
            )

        for line_number, row in enumerate(reader, start=2):

            try:
                asset = row["asset"].strip()

                if not asset:
                    raise ValueError("Empty asset")

                timestamp = float(row["timestamp"])
                price = Decimal(row["price"].strip())

                if timestamp <= 0:
                    raise ValueError("Invalid timestamp")

                if not price.is_finite() or price <= 0:
                    raise ValueError("Invalid price")

                timestamp_utc = parse_utc(
                    row["timestamp_utc"]
                )

                expected_timestamp = timestamp_utc.timestamp()

                difference = abs(
                    timestamp - expected_timestamp
                )

                if difference > TIMESTAMP_TOLERANCE_SECONDS:
                    timestamp_mismatches.append({
                        "line": line_number,
                        "asset": asset,
                        "difference_seconds": round(
                            timestamp - expected_timestamp,
                            6,
                        ),
                    })

                previous = last_timestamp_by_asset.get(asset)

                if previous is not None and timestamp < previous:
                    out_of_order.append({
                        "line": line_number,
                        "asset": asset,
                        "timestamp": timestamp,
                        "previous_timestamp": previous,
                    })

                last_timestamp_by_asset[asset] = timestamp

                duplicate_key = (
                    asset,
                    timestamp,
                    price,
                )

                if duplicate_key in seen:
                    duplicates.append({
                        "line": line_number,
                        "asset": asset,
                        "timestamp": timestamp,
                        "price": str(price),
                    })
                    continue

                seen.add(duplicate_key)

                ticks.append({
                    "asset": asset,
                    "timestamp": timestamp,
                    "price": price,
                })

            except (
                ValueError,
                TypeError,
                KeyError,
                InvalidOperation,
                OverflowError,
            ) as error:

                invalid_rows.append({
                    "line": line_number,
                    "error": str(error),
                })

    if not ticks:
        raise ValueError("No valid ticks found.")

    return {
        "ticks": ticks,
        "invalid_rows": invalid_rows,
        "duplicates": duplicates,
        "out_of_order": out_of_order,
        "timestamp_mismatches": timestamp_mismatches,
    }


def build_candles(ticks):
    """Build OHLC candles independently for each asset."""

    grouped = defaultdict(list)

    for tick in ticks:
        grouped[tick["asset"]].append(tick)

    candles = []
    missing_intervals = []

    for asset, asset_ticks in grouped.items():

        asset_ticks.sort(
            key=lambda item: item["timestamp"]
        )

        for timeframe, seconds in TIMEFRAMES.items():

            buckets = defaultdict(list)

            for tick in asset_ticks:

                bucket_start = (
                    int(tick["timestamp"] // seconds)
                    * seconds
                )

                buckets[bucket_start].append(tick)

            bucket_starts = sorted(buckets.keys())

            if not bucket_starts:
                continue

            first_bucket = bucket_starts[0]

            # Detect gaps without inventing candles.
            for previous, current in zip(
                bucket_starts,
                bucket_starts[1:],
            ):

                gap = current - previous

                if gap > seconds:

                    missing_count = (
                        gap // seconds
                    ) - 1

                    missing_intervals.append({
                        "asset": asset,
                        "timeframe": timeframe,
                        "after": utc_string(previous),
                        "before": utc_string(current),
                        "missing_intervals": missing_count,
                    })

            for bucket_start in bucket_starts:

                bucket_ticks = buckets[bucket_start]

                prices = [
                    item["price"]
                    for item in bucket_ticks
                ]

                bucket_end = bucket_start + seconds

                # The first candle is always incomplete because
                # collection may have started midway through it.
                is_complete = (
                    bucket_start != first_bucket
                    and bucket_end <= asset_ticks[-1]["timestamp"]
                )

                candles.append({
                    "asset": asset,
                    "timeframe": timeframe,
                    "candle_start_utc": utc_string(
                        bucket_start
                    ),
                    "candle_end_utc": utc_string(
                        bucket_end
                    ),
                    "open": str(prices[0]),
                    "high": str(max(prices)),
                    "low": str(min(prices)),
                    "close": str(prices[-1]),
                    "tick_count": len(prices),
                    "is_complete": is_complete,
                })

    candles.sort(
        key=lambda candle: (
            candle["asset"],
            TIMEFRAMES[candle["timeframe"]],
            candle["candle_start_utc"],
        )
    )

    return candles, missing_intervals


def save_candles(candles, path):
    """Save generated candles to CSV."""

    fields = [
        "asset",
        "timeframe",
        "candle_start_utc",
        "candle_end_utc",
        "open",
        "high",
        "low",
        "close",
        "tick_count",
        "is_complete",
    ]

    with path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fields,
        )

        writer.writeheader()
        writer.writerows(candles)


def build_quality_report(
    data,
    candles,
    missing_intervals,
):
    """Generate machine-readable data-quality report."""

    ticks = data["ticks"]

    assets = sorted({
        tick["asset"]
        for tick in ticks
    })

    candle_summary = {}

    for asset in assets:

        candle_summary[asset] = {}

        for timeframe in TIMEFRAMES:

            selected = [
                candle
                for candle in candles
                if candle["asset"] == asset
                and candle["timeframe"] == timeframe
            ]

            candle_summary[asset][timeframe] = {
                "total_candles": len(selected),

                "complete_candles": sum(
                    candle["is_complete"]
                    for candle in selected
                ),

                "incomplete_candles": sum(
                    not candle["is_complete"]
                    for candle in selected
                ),
            }

    return {
        "project": "SPECTRA-AI",

        "experiment": "pocket-option-demo-candle-engine",

        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "research_only": True,

        "trading_enabled": False,

        "input_file": str(INPUT_FILE),

        "assets": assets,

        "tick_summary": {
            "valid_ticks": len(ticks),

            "first_tick_utc": utc_string(
                min(t["timestamp"] for t in ticks)
            ),

            "last_tick_utc": utc_string(
                max(t["timestamp"] for t in ticks)
            ),
        },

        "data_quality": {
            "invalid_rows": len(data["invalid_rows"]),

            "exact_duplicates": len(data["duplicates"]),

            "out_of_order_rows": len(data["out_of_order"]),

            "timestamp_mismatches": len(
                data["timestamp_mismatches"]
            ),

            "missing_intervals": len(missing_intervals),
        },

        "candle_summary": candle_summary,

        "missing_interval_details": missing_intervals,

        "warnings": [
            "Tick count represents feed updates, not exchange volume.",
            "OTC and non-OTC assets are processed separately.",
            "Missing intervals are reported, not filled with synthetic prices.",
            "The first candle is treated as incomplete.",
            "The final candle is incomplete until its interval closes.",
            "Candle generation does not establish a profitable trading edge.",
            "This engine does not execute trades.",
        ],
    }


def main():

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    logger.info("Starting SPECTRA-AI candle engine.")

    data = load_ticks(INPUT_FILE)

    logger.info(
        "Loaded %s valid ticks.",
        len(data["ticks"]),
    )

    candles, missing_intervals = build_candles(
        data["ticks"]
    )

    candle_file = (
        OUTPUT_DIR / "pocket_option_candles.csv"
    )

    report_file = (
        OUTPUT_DIR / "data_quality_report.json"
    )

    save_candles(
        candles,
        candle_file,
    )

    report = build_quality_report(
        data,
        candles,
        missing_intervals,
    )

    report["diagnostic_examples"] = {
        "invalid_rows": data["invalid_rows"][:20],

        "duplicates": data["duplicates"][:20],

        "out_of_order": data["out_of_order"][:20],

        "timestamp_mismatches": (
            data["timestamp_mismatches"][:20]
        ),
    }

    with report_file.open(
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(
            report,
            file,
            indent=2,
        )

    logger.info("CANDLE GENERATION COMPLETED.")

    for asset, timeframes in report[
        "candle_summary"
    ].items():

        for timeframe, summary in timeframes.items():

            logger.info(
                "%s %s: %s total, %s complete, %s incomplete",
                asset,
                timeframe,
                summary["total_candles"],
                summary["complete_candles"],
                summary["incomplete_candles"],
            )

    logger.info(
        "Data-quality issues: invalid=%s, duplicates=%s, "
        "out_of_order=%s, timestamp_mismatches=%s, "
        "missing_intervals=%s",

        report["data_quality"]["invalid_rows"],

        report["data_quality"]["exact_duplicates"],

        report["data_quality"]["out_of_order_rows"],

        report["data_quality"]["timestamp_mismatches"],

        report["data_quality"]["missing_intervals"],
    )

    logger.info("Candles saved: %s", candle_file)

    logger.info("Quality report saved: %s", report_file)


if __name__ == "__main__":
    main()
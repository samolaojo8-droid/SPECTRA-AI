#!/usr/bin/env python3
"""
SPECTRA-AI Pocket Option Tick-to-Candle Engine.

Features:
1. Standard and historical DEMO tick ingestion.
2. OHLC candle generation.
3. Timestamp and duplicate validation.
4. Missing candle interval detection.
5. Per-candle tick coverage analysis.
6. Maximum observation-gap detection.
7. Backtest eligibility classification.
8. Machine-readable quality reporting.

Research only.
No trading or order execution.
"""

import argparse
import csv
import json
import logging
import math

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median


DEFAULT_INPUT = Path(
    "artifacts/ticks/pocket_option_ticks.csv"
)

DEFAULT_OUTPUT_DIR = Path(
    "artifacts/candles"
)

TIMEFRAMES = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
}

# Provisional research thresholds.
# These should be calibrated against observed feed behaviour.
COVERAGE_THRESHOLDS = {
    "1m": {
        "minimum_ticks": 3,
        "maximum_gap_seconds": 15,
    },
    "5m": {
        "minimum_ticks": 5,
        "maximum_gap_seconds": 30,
    },
    "15m": {
        "minimum_ticks": 10,
        "maximum_gap_seconds": 60,
    },
}

TIMESTAMP_TOLERANCE_SECONDS = 1.5


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger("SPECTRA-CANDLE-ENGINE")


def parse_arguments():

    parser = argparse.ArgumentParser(
        description="Build research-only Pocket Option candles."
    )

    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help="Input tick CSV file.",
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory.",
    )

    return parser.parse_args()


def parse_utc(value):

    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if parsed.tzinfo is None:
        raise ValueError(
            "Timestamp has no timezone information."
        )

    return parsed.astimezone(timezone.utc)


def utc_string(timestamp):

    return datetime.fromtimestamp(
        timestamp,
        timezone.utc,
    ).isoformat()


def load_ticks(path):

    if not path.exists():
        raise FileNotFoundError(
            f"Tick file not found: {path}"
        )

    ticks = []
    invalid_rows = []
    timestamp_mismatches = []
    duplicates = []
    out_of_order = []

    seen = set()
    last_timestamp_by_asset = {}
    session_ids = set()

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

        if (
            not reader.fieldnames
            or not required.issubset(set(reader.fieldnames))
        ):
            raise ValueError(
                f"CSV must contain: {sorted(required)}"
            )

        has_session_id = (
            "session_id" in reader.fieldnames
        )

        for line_number, row in enumerate(
            reader,
            start=2,
        ):

            try:

                asset = row["asset"].strip()

                if not asset:
                    raise ValueError("Empty asset.")

                timestamp = float(
                    row["timestamp"]
                )

                if (
                    not math.isfinite(timestamp)
                    or timestamp <= 0
                ):
                    raise ValueError(
                        "Invalid timestamp."
                    )

                price = Decimal(
                    row["price"].strip()
                )

                if (
                    not price.is_finite()
                    or price <= 0
                ):
                    raise ValueError(
                        "Invalid price."
                    )

                timestamp_utc = parse_utc(
                    row["timestamp_utc"]
                )

                expected_timestamp = (
                    timestamp_utc.timestamp()
                )

                difference = (
                    timestamp - expected_timestamp
                )

                if abs(difference) > TIMESTAMP_TOLERANCE_SECONDS:

                    timestamp_mismatches.append({
                        "line": line_number,
                        "asset": asset,
                        "difference_seconds": round(
                            difference,
                            6,
                        ),
                    })

                previous = last_timestamp_by_asset.get(
                    asset
                )

                if (
                    previous is not None
                    and timestamp < previous
                ):

                    out_of_order.append({
                        "line": line_number,
                        "asset": asset,
                        "timestamp": timestamp,
                        "previous_timestamp": previous,
                    })

                last_timestamp_by_asset[asset] = timestamp

                session_id = ""

                if has_session_id:

                    session_id = (
                        row.get("session_id") or ""
                    ).strip()

                    if session_id:
                        session_ids.add(session_id)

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
                    "session_id": session_id,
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
        raise ValueError(
            "No valid ticks found."
        )

    if len(session_ids) > 1:
        raise ValueError(
            "Multiple historical session IDs found."
        )

    return {
        "ticks": ticks,
        "invalid_rows": invalid_rows,
        "duplicates": duplicates,
        "out_of_order": out_of_order,
        "timestamp_mismatches": timestamp_mismatches,
        "session_id": (
            next(iter(session_ids))
            if session_ids
            else None
        ),
    }


def analyze_candle_coverage(
    bucket_ticks,
    bucket_start,
    timeframe,
    boundary_complete,
):

    seconds = TIMEFRAMES[timeframe]

    thresholds = COVERAGE_THRESHOLDS[timeframe]

    minimum_ticks = thresholds["minimum_ticks"]

    maximum_allowed_gap = (
        thresholds["maximum_gap_seconds"]
    )

    timestamps = sorted(
        tick["timestamp"]
        for tick in bucket_ticks
    )

    first_tick = timestamps[0]
    last_tick = timestamps[-1]

    bucket_end = bucket_start + seconds

    leading_gap = max(
        0.0,
        first_tick - bucket_start,
    )

    trailing_gap = max(
        0.0,
        bucket_end - last_tick,
    )

    internal_gaps = [
        current - previous
        for previous, current in zip(
            timestamps,
            timestamps[1:],
        )
    ]

    maximum_internal_gap = (
        max(internal_gaps)
        if internal_gaps
        else 0.0
    )

    all_gaps = [
        leading_gap,
        trailing_gap,
        *internal_gaps,
    ]

    maximum_observation_gap = max(
        all_gaps
    )

    observed_span = (
        last_tick - first_tick
    )

    observed_span_ratio = (
        observed_span / seconds
    )

    failures = []

    if not boundary_complete:

        failures.append(
            "INCOMPLETE_COLLECTION_BOUNDARY"
        )

    if len(timestamps) < minimum_ticks:

        failures.append(
            "INSUFFICIENT_TICK_COUNT"
        )

    if maximum_observation_gap > maximum_allowed_gap:

        failures.append(
            "EXCESSIVE_OBSERVATION_GAP"
        )

    coverage_pass = not failures

    return {
        "coverage_status": (
            "QUALIFIED"
            if coverage_pass
            else "NOT_QUALIFIED"
        ),

        "backtest_eligible": coverage_pass,

        "coverage_failures": failures,

        "tick_count": len(timestamps),

        "minimum_required_ticks": minimum_ticks,

        "leading_gap_seconds": round(
            leading_gap,
            3,
        ),

        "trailing_gap_seconds": round(
            trailing_gap,
            3,
        ),

        "maximum_internal_gap_seconds": round(
            maximum_internal_gap,
            3,
        ),

        "maximum_observation_gap_seconds": round(
            maximum_observation_gap,
            3,
        ),

        "maximum_allowed_gap_seconds": (
            maximum_allowed_gap
        ),

        "observed_span_seconds": round(
            observed_span,
            3,
        ),

        "observed_span_ratio": round(
            observed_span_ratio,
            4,
        ),

        "first_tick_utc": utc_string(
            first_tick
        ),

        "last_tick_utc": utc_string(
            last_tick
        ),
    }


def build_candles(ticks):

    grouped = defaultdict(list)

    for tick in ticks:
        grouped[tick["asset"]].append(tick)

    candles = []
    missing_intervals = []

    for asset, asset_ticks in grouped.items():

        asset_ticks.sort(
            key=lambda item: item["timestamp"]
        )

        collection_start = (
            asset_ticks[0]["timestamp"]
        )

        collection_end = (
            asset_ticks[-1]["timestamp"]
        )

        for timeframe, seconds in TIMEFRAMES.items():

            buckets = defaultdict(list)

            for tick in asset_ticks:

                bucket_start = (
                    int(tick["timestamp"] // seconds)
                    * seconds
                )

                buckets[bucket_start].append(tick)

            bucket_starts = sorted(
                buckets.keys()
            )

            if not bucket_starts:
                continue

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

                bucket_ticks.sort(
                    key=lambda item: item["timestamp"]
                )

                prices = [
                    item["price"]
                    for item in bucket_ticks
                ]

                bucket_end = (
                    bucket_start + seconds
                )

                boundary_complete = (
                    collection_start <= bucket_start
                    and collection_end >= bucket_end
                )

                coverage = analyze_candle_coverage(
                    bucket_ticks=bucket_ticks,
                    bucket_start=bucket_start,
                    timeframe=timeframe,
                    boundary_complete=boundary_complete,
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

                    "is_complete": boundary_complete,

                    **coverage,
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

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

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

        "coverage_status",
        "backtest_eligible",
        "coverage_failures",

        "minimum_required_ticks",

        "leading_gap_seconds",
        "trailing_gap_seconds",

        "maximum_internal_gap_seconds",
        "maximum_observation_gap_seconds",
        "maximum_allowed_gap_seconds",

        "observed_span_seconds",
        "observed_span_ratio",

        "first_tick_utc",
        "last_tick_utc",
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

        for candle in candles:

            row = dict(candle)

            row["coverage_failures"] = json.dumps(
                row["coverage_failures"]
            )

            writer.writerow(row)


def build_quality_report(
    data,
    candles,
    missing_intervals,
    input_file,
):

    ticks = data["ticks"]

    assets = sorted({
        tick["asset"]
        for tick in ticks
    })

    candle_summary = {}

    coverage_summary = {}

    for asset in assets:

        candle_summary[asset] = {}

        coverage_summary[asset] = {}

        for timeframe in TIMEFRAMES:

            selected = [
                candle
                for candle in candles
                if candle["asset"] == asset
                and candle["timeframe"] == timeframe
            ]

            qualified = [
                candle
                for candle in selected
                if candle["backtest_eligible"]
            ]

            maximum_gaps = [
                candle["maximum_observation_gap_seconds"]
                for candle in selected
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

            coverage_summary[asset][timeframe] = {

                "qualified_candles": len(qualified),

                "not_qualified_candles": (
                    len(selected) - len(qualified)
                ),

                "backtest_eligible_candles": len(
                    qualified
                ),

                "median_maximum_observation_gap_seconds": (
                    round(median(maximum_gaps), 3)
                    if maximum_gaps
                    else None
                ),

                "thresholds": (
                    COVERAGE_THRESHOLDS[timeframe]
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

        "account_mode": "DEMO",

        "input_file": str(input_file),

        "session_id": data["session_id"],

        "assets": assets,

        "tick_summary": {

            "valid_ticks": len(ticks),

            "first_tick_utc": utc_string(
                min(
                    tick["timestamp"]
                    for tick in ticks
                )
            ),

            "last_tick_utc": utc_string(
                max(
                    tick["timestamp"]
                    for tick in ticks
                )
            ),
        },

        "data_quality": {

            "invalid_rows": len(
                data["invalid_rows"]
            ),

            "exact_duplicates": len(
                data["duplicates"]
            ),

            "out_of_order_rows": len(
                data["out_of_order"]
            ),

            "timestamp_mismatches": len(
                data["timestamp_mismatches"]
            ),

            "missing_intervals": len(
                missing_intervals
            ),
        },

        "candle_summary": candle_summary,

        "coverage_summary": coverage_summary,

        "missing_interval_details": missing_intervals,

        "coverage_methodology": {

            "boundary_check": (
                "Collection must cover the complete candle interval."
            ),

            "gap_check": (
                "Maximum gap includes leading, internal and trailing gaps."
            ),

            "tick_count_check": (
                "Each timeframe has a provisional minimum tick count."
            ),

            "backtest_eligibility": (
                "A candle must pass all configured coverage checks."
            ),

            "important_limitation": (
                "Passing coverage checks does not prove market-data "
                "accuracy or establish a profitable trading edge."
            ),
        },

        "warnings": [

            "Tick count represents feed updates, not exchange volume.",

            "OTC and non-OTC assets are processed separately.",

            "Missing intervals are reported, not filled with synthetic prices.",

            "Collection completeness does not guarantee uninterrupted coverage.",

            "Coverage thresholds are provisional research settings.",

            "Backtest eligibility is a data-quality gate, not a strategy validation.",

            "Candle generation does not establish a profitable trading edge.",

            "This engine does not execute trades.",
        ],
    }


def main():

    args = parse_arguments()

    input_file = args.input

    if args.output_dir is not None:

        output_dir = args.output_dir

    elif "historical" in input_file.parts:

        output_dir = (
            input_file.parent / "candles"
        )

    else:

        output_dir = DEFAULT_OUTPUT_DIR

    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    logger.info(
        "Starting SPECTRA-AI candle engine."
    )

    logger.info(
        "Input file: %s",
        input_file,
    )

    logger.info(
        "Output directory: %s",
        output_dir,
    )

    data = load_ticks(input_file)

    logger.info(
        "Loaded %s valid ticks.",
        len(data["ticks"]),
    )

    candles, missing_intervals = build_candles(
        data["ticks"]
    )

    candle_file = (
        output_dir / "pocket_option_candles.csv"
    )

    report_file = (
        output_dir / "data_quality_report.json"
    )

    save_candles(
        candles,
        candle_file,
    )

    report = build_quality_report(
        data,
        candles,
        missing_intervals,
        input_file,
    )

    report["diagnostic_examples"] = {

        "invalid_rows": (
            data["invalid_rows"][:20]
        ),

        "duplicates": (
            data["duplicates"][:20]
        ),

        "out_of_order": (
            data["out_of_order"][:20]
        ),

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

    logger.info(
        "CANDLE GENERATION COMPLETED."
    )

    for asset, timeframes in report[
        "coverage_summary"
    ].items():

        for timeframe, summary in timeframes.items():

            logger.info(
                "%s %s: %s eligible, %s not eligible",
                asset,
                timeframe,
                summary["qualified_candles"],
                summary["not_qualified_candles"],
            )

    logger.info(
        "Invalid rows: %s",
        report["data_quality"]["invalid_rows"],
    )

    logger.info(
        "Duplicates: %s",
        report["data_quality"]["exact_duplicates"],
    )

    logger.info(
        "Missing intervals: %s",
        report["data_quality"]["missing_intervals"],
    )

    logger.info(
        "Candles saved: %s",
        candle_file,
    )

    logger.info(
        "Quality report saved: %s",
        report_file,
    )


if __name__ == "__main__":
    main()
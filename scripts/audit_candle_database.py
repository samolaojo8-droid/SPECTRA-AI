#!/usr/bin/env python3
"""Read-only integrity audit for SPECTRA-AI's persisted market candles.

This module issues SELECT statements only. It deliberately does not construct
CandleRepository because that repository's constructor calls
Base.metadata.create_all(), which is inappropriate for a read-only audit.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from config import config
from database.candle_repository import CandleRepository, MarketCandle


TIMEFRAME_SECONDS = dict(CandleRepository.TIMEFRAMES)
VALID_MARKETS = CandleRepository.VALID_MARKETS
MAX_GAP_DETAILS = 100


def _finite_positive(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def audit_rows(
    rows: Iterable[dict[str, Any]],
    *,
    now_timestamp: int | None = None,
) -> dict[str, Any]:
    """Audit candle rows without modifying them."""
    if now_timestamp is None:
        now_timestamp = int(datetime.now(timezone.utc).timestamp())

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    invalid_records: list[dict[str, Any]] = []
    duplicate_keys: set[tuple[str, str, str, int]] = set()
    seen: set[tuple[str, str, str, int]] = set()
    total_rows = 0
    future_timestamps = 0

    for index, row in enumerate(rows, start=1):
        total_rows += 1
        symbol = str(row.get("symbol", "")).strip().upper()
        market = str(row.get("market", "")).strip().upper()
        timeframe = str(row.get("timeframe", "")).strip().lower()
        timestamp = row.get("time")
        errors: list[str] = []

        if not symbol:
            errors.append("EMPTY_SYMBOL")
        if market not in VALID_MARKETS:
            errors.append("INVALID_MARKET")
        if timeframe not in TIMEFRAME_SECONDS:
            errors.append("UNSUPPORTED_TIMEFRAME")
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
            errors.append("INVALID_TIMESTAMP")
        elif timeframe in TIMEFRAME_SECONDS and timestamp % TIMEFRAME_SECONDS[timeframe] != 0:
            errors.append("MISALIGNED_TIMESTAMP")

        prices: dict[str, float] = {}
        for field in ("open", "high", "low", "close"):
            value = row.get(field)
            if not _finite_positive(value):
                errors.append(f"INVALID_{field.upper()}")
            else:
                prices[field] = float(value)

        if len(prices) == 4:
            if prices["high"] < prices["low"]:
                errors.append("HIGH_BELOW_LOW")
            if prices["high"] < max(prices["open"], prices["close"]):
                errors.append("HIGH_BELOW_OPEN_OR_CLOSE")
            if prices["low"] > min(prices["open"], prices["close"]):
                errors.append("LOW_ABOVE_OPEN_OR_CLOSE")

        if errors:
            invalid_records.append({
                "row_number": index,
                "symbol": symbol,
                "market": market,
                "timeframe": timeframe,
                "time": timestamp if isinstance(timestamp, int) else None,
                "errors": sorted(set(errors)),
            })
            continue

        key = (symbol, market, timeframe, timestamp)
        if key in seen:
            duplicate_keys.add(key)
        else:
            seen.add(key)

        if timestamp > now_timestamp:
            future_timestamps += 1
        grouped[(symbol, market, timeframe)].append(row)

    series_reports: list[dict[str, Any]] = []
    total_missing_intervals = 0
    total_observed_intervals = 0
    gap_details: list[dict[str, Any]] = []

    for (symbol, market, timeframe), series_rows in sorted(grouped.items()):
        interval = TIMEFRAME_SECONDS[timeframe]
        timestamps = sorted({int(row["time"]) for row in series_rows})
        gaps: list[dict[str, Any]] = []

        for previous, current in zip(timestamps, timestamps[1:]):
            missing = max(0, ((current - previous) // interval) - 1)
            if missing:
                total_missing_intervals += missing
                gaps.append({
                    "after_utc": datetime.fromtimestamp(previous, timezone.utc).isoformat(),
                    "before_utc": datetime.fromtimestamp(current, timezone.utc).isoformat(),
                    "missing_intervals": missing,
                })

        expected = ((timestamps[-1] - timestamps[0]) // interval) + 1 if timestamps else 0
        observed = len(timestamps)
        total_observed_intervals += observed
        latest = timestamps[-1] if timestamps else None

        series_reports.append({
            "symbol": symbol,
            "market": market,
            "timeframe": timeframe,
            "candle_count": len(series_rows),
            "unique_timestamps": observed,
            "first_candle_utc": datetime.fromtimestamp(timestamps[0], timezone.utc).isoformat() if timestamps else None,
            "latest_candle_utc": datetime.fromtimestamp(latest, timezone.utc).isoformat() if latest is not None else None,
            "latest_candle_age_seconds": max(0, now_timestamp - latest) if latest is not None else None,
            "expected_intervals_between_first_and_last": expected,
            "missing_intervals": sum(gap["missing_intervals"] for gap in gaps),
            "gap_count": len(gaps),
            "gap_details": gaps[:MAX_GAP_DETAILS],
            "status": "GAPS_DETECTED" if gaps else "PASS",
        })

        for gap in gaps:
            if len(gap_details) < MAX_GAP_DETAILS:
                gap_details.append({
                    "symbol": symbol,
                    "market": market,
                    "timeframe": timeframe,
                    **gap,
                })

    duplicate_count = len(duplicate_keys)
    if total_rows == 0:
        overall_status = "INSUFFICIENT_DATA"
    elif invalid_records or duplicate_count or future_timestamps:
        overall_status = "FAIL"
    elif total_missing_intervals:
        overall_status = "WARNING"
    else:
        overall_status = "PASS"

    return {
        "project": "SPECTRA-AI",
        "audit": "persisted-candle-database-integrity",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "account_mode": "DEMO",
        "trading_enabled": False,
        "overall_status": overall_status,
        "summary": {
            "total_rows_read": total_rows,
            "valid_series": len(series_reports),
            "invalid_rows": len(invalid_records),
            "duplicate_candle_keys": duplicate_count,
            "future_timestamps": future_timestamps,
            "missing_intervals": total_missing_intervals,
            "observed_unique_candles": total_observed_intervals,
        },
        "series": series_reports,
        "invalid_records": invalid_records[:MAX_GAP_DETAILS],
        "duplicate_keys": [
            {"symbol": s, "market": m, "timeframe": tf, "time": ts}
            for s, m, tf, ts in sorted(duplicate_keys)[:MAX_GAP_DETAILS]
        ],
        "gap_details_truncated": sum(item["gap_count"] for item in series_reports) > len(gap_details),
        "gap_details": gap_details,
        "methodology": [
            "NORMAL and OTC are audited as separate series.",
            "Duplicate identity is symbol + market + timeframe + candle timestamp.",
            "Gap counts are measured only between the first and last observed candle in each series.",
            "No missing intervals are inferred before the first or after the last stored candle.",
            "The database audit issues SELECT statements only and does not initialize or migrate tables.",
            "A passing integrity audit does not establish strategy profitability or provider quote accuracy.",
            "Stored tick counts are feed-update counts, not exchange-traded volume.",
        ],
    }


def audit_database(database_url: str | None = None) -> dict[str, Any]:
    """Read persisted candles using a SELECT-only SQLAlchemy session."""
    resolved_url = database_url or config.DATABASE_URL
    if not isinstance(resolved_url, str) or not resolved_url.strip():
        raise ValueError("A non-empty database URL is required for the audit.")

    engine = create_engine(resolved_url, pool_pre_ping=True)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with session_factory() as session:
            records = session.scalars(
                select(MarketCandle).order_by(
                    MarketCandle.symbol,
                    MarketCandle.market,
                    MarketCandle.timeframe,
                    MarketCandle.time,
                    MarketCandle.id,
                )
            ).all()
            rows = [
                {
                    "symbol": record.symbol,
                    "market": record.market,
                    "timeframe": record.timeframe,
                    "time": record.time,
                    "open": record.open,
                    "high": record.high,
                    "low": record.low,
                    "close": record.close,
                }
                for record in records
            ]
        return audit_rows(rows)
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run a read-only integrity audit of persisted SPECTRA candles."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("artifacts/database_audit/candle_database_quality_report.json"),
        help="Where to write the JSON audit report.",
    )
    args = parser.parse_args()

    report = audit_database()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Audit report saved to: {args.output}")
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

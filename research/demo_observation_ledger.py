"""Appendable research ledger for read-only Pocket Option DEMO observations.

Candle-derived outcomes are explicitly proxies. Platform payout and settlement
remain UNKNOWN unless independently verified by a separate read-only source.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_observation_ledger(
    records: list[dict[str, Any]],
    *,
    symbol: str,
    market: str,
    timeframe_seconds: int = 60,
    expiry_seconds: int = 60,
    dataset_sha256: str | None = None,
) -> list[dict[str, Any]]:
    """Convert strict-baseline backtest records into auditable ledger entries."""
    if timeframe_seconds != 60 or expiry_seconds != 60:
        raise ValueError("This ledger currently supports the original 1m chart / 1m expiry baseline only.")
    output = []
    for record in records:
        signal_time = int(record["signal_time"])
        diagnostics = record.get("diagnostics") or {}
        output.append({
            "schema_version": 1,
            "record_type": "DEMO_SIGNAL_OBSERVATION",
            "research_only": True,
            "trading_enabled": False,
            "orders_placed": False,
            "provider": "pocket-option",
            "account_mode": "DEMO",
            "symbol": str(record.get("symbol", symbol)).upper(),
            "market": str(record.get("market", market)).upper(),
            "timeframe": "1m",
            "expiration": "1m",
            "direction": record.get("signal"),
            "qualification_score": record.get("score"),
            "signal_candle_close_time_utc_epoch": signal_time - timeframe_seconds,
            "entry_time_utc_epoch": signal_time,
            "expiry_time_utc_epoch": signal_time + expiry_seconds,
            "strategy": {
                "name": "original_four_indicator_confluence",
                "qualification": "all_four_checks_pass_score_100",
                "indicator_snapshot": diagnostics,
                "checks": diagnostics.get("strategy_checks"),
            },
            "market_regime": diagnostics.get("regime"),
            "data_quality": {
                "diagnostics_available": diagnostics.get("available") is True,
                "snapshot_calculation": diagnostics.get("calculation"),
                "dataset_sha256": dataset_sha256,
                "source_candle_gap_validation": "PASSED_FOR_COLLECTION",
            },
            "payout": {
                "value_percent": None,
                "retrieved_at": None,
                "verified": False,
                "status": "UNKNOWN_NOT_COLLECTED",
            },
            "entry_observation": {
                "price": record.get("entry_price"),
                "source": "OHLC_BACKTEST_PROXY_NOT_PLATFORM_QUOTE",
                "quote_timestamp_utc_epoch": None,
                "quote_verified": False,
            },
            "expiry_observation": {
                "price": record.get("exit_price"),
                "source": "OHLC_BACKTEST_PROXY_NOT_PLATFORM_QUOTE",
                "quote_timestamp_utc_epoch": None,
                "quote_verified": False,
            },
            "candle_proxy_outcome": {
                "result": record.get("result"),
                "status": record.get("status"),
                "method": "NEXT_CANDLE_OPEN_TO_EXPIRY_CANDLE_CLOSE",
            },
            "platform_settlement": {
                "result": None,
                "verified": False,
                "status": "UNKNOWN_NO_READ_ONLY_SETTLEMENT_SOURCE",
            },
            "limitations": [
                "OHLC proxy outcome is not a Pocket Option platform settlement.",
                "Entry and expiry prices are candle-derived backtest proxies, not captured platform quotes.",
                "Payout was not retrieved; no payout-adjusted ROI is calculated.",
                "No order or execution endpoint was used.",
            ],
        })
    return output


def write_observation_ledger(path: str | Path, entries: list[dict[str, Any]]) -> None:
    """Write one JSON object per line; never silently overwrite an existing ledger."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if destination.exists() else "w"
    with destination.open(mode, encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + chr(10))

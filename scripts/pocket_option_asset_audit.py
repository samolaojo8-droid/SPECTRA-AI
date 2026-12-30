"""Read-only audit of Pocket Option NORMAL-market FX assets.

Checks SDK enum support first, then requests a small DEMO historical candle
sample for each candidate. It never imports or calls order/execution APIs.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import importlib.metadata
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

# Running a file from scripts/ puts that directory, not the repository root,
# on sys.path. Add the root so project packages such as data/ are importable.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient, MarketDataError

CANDIDATE_ASSETS = (
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "USDCAD",
    "AUDUSD",
    "NZDUSD",
    "EURJPY",
    "GBPJPY",
    "EURGBP",
    "AUDJPY",
)


def sdk_asset_support(symbol: str) -> tuple[bool, str | None]:
    """Return whether the installed SDK exposes this NORMAL asset."""
    try:
        from pocket_option.models import Asset
    except ImportError as exc:
        return False, f"SDK_IMPORT_ERROR:{type(exc).__name__}"
    try:
        getattr(Asset, symbol)
    except AttributeError:
        return False, "ASSET_NOT_IN_SDK_ENUM"
    return True, None


async def audit_asset(client: MarketDataClient, symbol: str, limit: int) -> dict:
    supported, sdk_error = sdk_asset_support(symbol)
    result = {
        "symbol": symbol,
        "market": "NORMAL",
        "sdk_supported": supported,
        "sdk_error": sdk_error,
        "data_status": "NOT_TESTED",
        "candles_received": 0,
        "gap_runs": None,
        "missing_bars": None,
        "signal_data_eligible": False,
        "error": None,
    }
    if not supported:
        result["data_status"] = "SDK_UNSUPPORTED"
        return result

    try:
        payload = await client.get_candles(
            symbol=symbol,
            market="NORMAL",
            timeframe="1m",
            limit=limit,
        )
        candles = payload.get("candles", [])
        gaps = payload.get("gaps", {})
        result.update({
            "data_status": payload.get("status", "UNKNOWN"),
            "candles_received": len(candles),
            "gap_runs": gaps.get("runs"),
            "missing_bars": gaps.get("missingBars"),
            "signal_data_eligible": (
                payload.get("status") == "SUCCESS"
                and len(candles) >= limit
                and gaps.get("runs", 0) == 0
                and gaps.get("missingBars", 0) == 0
            ),
        })
        if not result["signal_data_eligible"]:
            result["data_status"] = "DATA_INCOMPLETE_OR_GAPPED"
    except MarketDataError as exc:
        result["data_status"] = "DATA_REQUEST_FAILED"
        result["error"] = str(exc)
    except Exception as exc:  # Keep one asset failure from aborting the audit.
        result["data_status"] = "UNEXPECTED_ERROR"
        result["error"] = type(exc).__name__
    return result


async def run_audit(limit: int) -> list[dict]:
    # A longer timeout plus two bounded retries gives intermittent assets such
    # as NZDUSD another chance without retrying unsupported SDK symbols.
    client = MarketDataClient(timeout=120)
    rows = []
    for index, symbol in enumerate(CANDIDATE_ASSETS, start=1):
        print(f"[{index}/{len(CANDIDATE_ASSETS)}] Auditing {symbol} NORMAL...")
        row = await audit_asset(client, symbol, limit)
        for retry_number in range(1, 3):
            if row["data_status"] != "DATA_REQUEST_FAILED" or "timed out" not in (row["error"] or "").lower():
                break
            delay = 5 * retry_number
            print(f"  Timeout; retrying {symbol} in {delay}s ({retry_number}/2)...")
            await asyncio.sleep(delay)
            row = await audit_asset(client, symbol, limit)
        rows.append(row)
        print(
            f"  SDK={row['sdk_supported']} DATA={row['data_status']} "
            f"CANDLES={row['candles_received']} ELIGIBLE={row['signal_data_eligible']}"
        )
        # Small pause between provider requests to avoid hammering the endpoint.
        if index < len(CANDIDATE_ASSETS):
            await asyncio.sleep(2)
    return rows


def write_reports(rows: list[dict], output_dir: Path, limit: int) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    stem = f"pocket_option_asset_audit_NORMAL_1m_{timestamp}"
    json_path = output_dir / f"{stem}.json"
    csv_path = output_dir / f"{stem}.csv"
    report = {
        "application": "SPECTRA-AI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "pocket-option",
        "account_mode": "DEMO",
        "market": "NORMAL",
        "timeframe": "1m",
        "requested_candles_per_asset": limit,
        "research_only": True,
        "trading_enabled": False,
        "execution": "DISABLED",
        "summary": {
            "assets_checked": len(rows),
            "sdk_supported": sum(bool(row["sdk_supported"]) for row in rows),
            "data_eligible": sum(bool(row["signal_data_eligible"]) for row in rows),
        },
        "assets": rows,
    }
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--output-dir", default="artifacts/asset-audit")
    args = parser.parse_args()
    if not 60 <= args.limit <= 500:
        parser.error("--limit must be between 60 and 500")
    logging.basicConfig(level=logging.WARNING)
    print("SPECTRA-AI POCKET OPTION DEMO ASSET AUDIT")
    print("Market: NORMAL | Timeframe: 1m | Execution: DISABLED")
    print(f"SDK package version: {importlib.metadata.version('pocket-option')}")
    rows = asyncio.run(run_audit(args.limit))
    json_path, csv_path = write_reports(rows, Path(args.output_dir), args.limit)
    print("ASSET AUDIT COMPLETE")
    print(f"SDK-supported assets: {sum(row['sdk_supported'] for row in rows)}/{len(rows)}")
    print(f"Data-eligible assets: {sum(row['signal_data_eligible'] for row in rows)}/{len(rows)}")
    print(f"JSON report: {json_path}")
    print(f"CSV report: {csv_path}")
    print("Research only: true")
    print("Trading enabled: false")
    print("No orders were placed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

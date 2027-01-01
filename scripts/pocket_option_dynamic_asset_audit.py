"""Read-only historical-data coverage audit for active Pocket Option DEMO assets."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.market_data import MarketDataClient, MarketDataError
from data.pocket_option_catalog import PocketOptionCatalog


async def run_audit(minimum_payout: int, timeout: float, candle_limit: int) -> dict:
    catalog = await PocketOptionCatalog(timeout=45).fetch()
    candidates = [
        row for row in catalog["assets"]
        if row.get("is_active") is True
        and row.get("payout_verified") is True
        and isinstance(row.get("payout_percent"), int)
        and row["payout_percent"] >= minimum_payout
    ]
    candidates.sort(key=lambda row: (row["market"], -row["payout_percent"], row["symbol"]))

    results = []
    for index, asset in enumerate(candidates, start=1):
        symbol = asset["symbol"]
        market = asset["market"]
        print(f"[{index}/{len(candidates)}] {market} {symbol} ({asset['payout_percent']}%)")
        row = {
            "symbol": symbol,
            "name": asset.get("name"),
            "market": market,
            "asset_type": asset.get("asset_type"),
            "payout_percent": asset["payout_percent"],
            "sdk_symbol_declared": asset.get("sdk_symbol_declared", False),
            "status": "NOT_TESTED",
            "candles_received": 0,
            "gap_runs": None,
            "missing_bars": None,
            "signal_data_eligible": False,
            "provider_symbol": None,
            "error": None,
        }
        try:
            payload = await MarketDataClient(timeout=timeout).get_candles(
                symbol=symbol,
                market=market,
                timeframe="1m",
                limit=candle_limit,
            )
            candles = payload.get("candles") or []
            gaps = payload.get("gaps") or {}
            row.update({
                "provider_symbol": payload.get("provider_symbol"),
                "candles_received": len(candles),
                "gap_runs": gaps.get("runs"),
                "missing_bars": gaps.get("missingBars"),
                "signal_data_eligible": (
                    payload.get("status") == "SUCCESS"
                    and len(candles) >= candle_limit
                    and gaps.get("runs", 0) == 0
                    and gaps.get("missingBars", 0) == 0
                ),
                "status": (
                    "HISTORY_GAPPED"
                    if gaps.get("runs", 0) > 0 or gaps.get("missingBars", 0) > 0
                    else "HISTORY_CONTIGUOUS"
                    if len(candles) >= candle_limit
                    else "INSUFFICIENT_HISTORY"
                    if candles
                    else "NO_HISTORICAL_CANDLES"
                ),
            })
        except MarketDataError as exc:
            row["status"] = "REQUEST_FAILED"
            row["error"] = str(exc)
        except Exception as exc:
            row["status"] = "UNEXPECTED_ERROR"
            row["error"] = type(exc).__name__
        results.append(row)
        print(
            f"  {row['status']}: {row['candles_received']} candles; "
            f"gaps={row['missing_bars']}; eligible={row['signal_data_eligible']}"
        )
        if index < len(candidates):
            await asyncio.sleep(1)  # gentle pacing between provider requests

    return {
        "application": "SPECTRA-AI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Pocket Option",
        "account_mode": "DEMO",
        "market_timeframe": "1m",
        "minimum_payout_percent": minimum_payout,
        "requested_candles_per_asset": candle_limit,
        "candidate_assets": len(candidates),
        "history_contiguous": sum(row["status"] == "HISTORY_CONTIGUOUS" for row in results),
        "history_gapped": sum(row["status"] == "HISTORY_GAPPED" for row in results),
        "insufficient_history": sum(row["status"] == "INSUFFICIENT_HISTORY" for row in results),
        "no_historical_candles": sum(row["status"] == "NO_HISTORICAL_CANDLES" for row in results),
        "unexpected_errors": sum(row["status"] == "UNEXPECTED_ERROR" for row in results),
        "request_failed": sum(row["status"] == "REQUEST_FAILED" for row in results),
        "signal_data_eligible": sum(row["signal_data_eligible"] for row in results),
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "assets": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minimum-payout", type=int, default=70)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--candles", type=int, default=60)
    parser.add_argument("--output-dir", default="artifacts/dynamic-asset-audit")
    args = parser.parse_args()
    if not 0 <= args.minimum_payout <= 100:
        parser.error("--minimum-payout must be between 0 and 100")
    if not 1 <= args.timeout <= 30:
        parser.error("--timeout must be between 1 and 30 seconds")
    if not 60 <= args.candles <= 500:
        parser.error("--candles must be between 60 and 500")

    report = asyncio.run(run_audit(args.minimum_payout, args.timeout, args.candles))
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "dynamic_asset_history_audit.json"
    csv_path = output / "dynamic_asset_history_audit.csv"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    fields = list(report["assets"][0].keys()) if report["assets"] else [
        "symbol", "name", "market", "asset_type", "payout_percent",
        "sdk_symbol_declared", "status", "candles_received", "gap_runs",
        "missing_bars", "signal_data_eligible", "provider_symbol", "error",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(report["assets"])

    print("DYNAMIC POCKET OPTION DEMO ASSET AUDIT COMPLETE")
    print(f"Candidates: {report['candidate_assets']}")
    print(f"Contiguous history: {report['history_contiguous']}")
    print(f"Gapped history: {report['history_gapped']}")
    print(f"Insufficient history: {report['insufficient_history']}")
    print(f"No historical candles: {report['no_historical_candles']}")
    print(f"Unexpected errors: {report['unexpected_errors']}")
    print(f"Request failures: {report['request_failed']}")
    print(f"Signal-data eligible: {report['signal_data_eligible']}")
    print(f"JSON: {json_path}")
    print(f"CSV: {csv_path}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0 if report["candidate_assets"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

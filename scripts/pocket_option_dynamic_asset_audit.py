"""Read-only historical coverage audit across all active Pocket Option DEMO assets."""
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


async def run_audit(timeout: float, candle_limit: int) -> dict:
    """Audit history independently of payout; payout is recorded, never filtered."""
    catalog = await PocketOptionCatalog(timeout=45).fetch()
    candidates = [
        row for row in catalog["assets"]
        if row.get("is_active") is True and row.get("sdk_model_compatible") is True
    ]
    candidates.sort(key=lambda row: (row["market"], row["symbol"]))
    results = []
    for index, asset in enumerate(candidates, start=1):
        symbol, market = asset["symbol"], asset["market"]
        payout = asset.get("payout_percent")
        payout_label = f"{payout}%" if asset.get("payout_verified") else "unverified"
        print(f"[{index}/{len(candidates)}] {market} {symbol} (payout snapshot: {payout_label})")
        row = {
            "symbol": symbol, "name": asset.get("name"), "market": market,
            "asset_type": asset.get("asset_type"), "payout_percent": payout,
            "payout_verified": asset.get("payout_verified") is True,
            "payout_retrieved_at": asset.get("retrieved_at"),
            "sdk_symbol_declared": asset.get("sdk_symbol_declared", False),
            "status": "NOT_TESTED", "candles_requested": candle_limit,
            "candles_received": 0, "gap_runs": None, "missing_bars": None,
            "history_eligible": False, "provider_symbol": None, "error": None,
        }
        try:
            payload = await MarketDataClient(timeout=timeout).get_candles(
                symbol=symbol, market=market, timeframe="1m", limit=candle_limit
            )
            candles, gaps = payload.get("candles") or [], payload.get("gaps") or {}
            row.update({
                "provider_symbol": payload.get("provider_symbol"),
                "candles_received": len(candles),
                "gap_runs": gaps.get("runs"),
                "missing_bars": gaps.get("missingBars"),
                "history_eligible": (
                    payload.get("status") == "SUCCESS" and len(candles) >= candle_limit
                    and gaps.get("runs", 0) == 0 and gaps.get("missingBars", 0) == 0
                ),
                "status": (
                    "HISTORY_GAPPED" if gaps.get("runs", 0) > 0 or gaps.get("missingBars", 0) > 0
                    else "HISTORY_CONTIGUOUS" if len(candles) >= candle_limit
                    else "INSUFFICIENT_HISTORY" if candles else "NO_HISTORICAL_CANDLES"
                ),
            })
        except MarketDataError as exc:
            row["status"], row["error"] = "REQUEST_FAILED", str(exc)
        except Exception as exc:
            row["status"], row["error"] = "UNEXPECTED_ERROR", type(exc).__name__
        results.append(row)
        print(
            f"  {row['status']}: {row['candles_received']}/{candle_limit} candles; "
            f"gap_runs={row['gap_runs']}; missing={row['missing_bars']}; "
            f"history_eligible={row['history_eligible']}"
        )
        if index < len(candidates):
            await asyncio.sleep(1)
    return {
        "application": "SPECTRA-AI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Pocket Option", "account_mode": "DEMO", "market_timeframe": "1m",
        "asset_selection_rule": "all active SDK-model-compatible assets; payout does not filter history coverage",
        "candidate_assets": len(candidates), "requested_candles_per_asset": candle_limit,
        "history_contiguous": sum(r["status"] == "HISTORY_CONTIGUOUS" for r in results),
        "history_gapped": sum(r["status"] == "HISTORY_GAPPED" for r in results),
        "insufficient_history": sum(r["status"] == "INSUFFICIENT_HISTORY" for r in results),
        "no_historical_candles": sum(r["status"] == "NO_HISTORICAL_CANDLES" for r in results),
        "unexpected_errors": sum(r["status"] == "UNEXPECTED_ERROR" for r in results),
        "request_failed": sum(r["status"] == "REQUEST_FAILED" for r in results),
        "history_eligible": sum(r["history_eligible"] for r in results),
        "research_only": True, "trading_enabled": False, "orders_placed": False,
        "assets": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--candles", type=int, default=500)
    parser.add_argument("--output-dir", default="artifacts/dynamic-asset-audit")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 30:
        parser.error("--timeout must be between 1 and 30 seconds")
    if not 60 <= args.candles <= 5000:
        parser.error("--candles must be between 60 and 5000")
    report = asyncio.run(run_audit(args.timeout, args.candles))
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path, csv_path = output / "dynamic_asset_history_audit.json", output / "dynamic_asset_history_audit.csv"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    fields = list(report["assets"][0].keys()) if report["assets"] else [
        "symbol", "name", "market", "asset_type", "payout_percent", "payout_verified",
        "payout_retrieved_at", "sdk_symbol_declared", "status", "candles_requested",
        "candles_received", "gap_runs", "missing_bars", "history_eligible",
        "provider_symbol", "error",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(report["assets"])
    print("DYNAMIC POCKET OPTION DEMO ASSET HISTORY AUDIT COMPLETE")
    for key in ("candidate_assets", "requested_candles_per_asset", "history_contiguous",
                "history_gapped", "insufficient_history", "no_historical_candles",
                "unexpected_errors", "request_failed", "history_eligible"):
        print(f"{key}: {report[key]}")
    print(f"JSON: {json_path}")
    print(f"CSV: {csv_path}")
    print("Payout recorded as a timestamped snapshot, not used to select assets.")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0 if report["candidate_assets"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

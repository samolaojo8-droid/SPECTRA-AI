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


async def run_audit(timeout: float, candle_limit: int) -> dict:
    catalog = await PocketOptionCatalog(timeout=45).fetch()
    candidates = [
        row for row in catalog["assets"]
        if row.get("is_active") is True
        and row.get("sdk_model_compatible") is True
    ]
    candidates.sort(key=lambda row: (row["market"], row["symbol"]))

    results = []
    for index, asset in enumerate(candidates, start=1):
        symbol, market = asset["symbol"], asset["market"]
        payout = asset.get("payout_percent") if asset.get("payout_verified") is True else None
        print(f"[{index}/{len(candidates)}] {market} {symbol} (payout={payout if payout is not None else 'unverified'}%)")
        row = {
            "symbol": symbol, "name": asset.get("name"), "market": market,
            "asset_type": asset.get("asset_type"), "payout_percent": payout,
            "payout_verified": asset.get("payout_verified") is True,
            "payout_snapshot_at": asset.get("retrieved_at") or catalog.get("retrieved_at"),
            "sdk_symbol_declared": asset.get("sdk_symbol_declared", False),
            "status": "NOT_TESTED", "candles_received": 0, "gap_runs": None,
            "missing_bars": None, "signal_data_eligible": False,
            "provider_symbol": None, "error": None,
        }
        try:
            payload = await MarketDataClient(timeout=timeout).get_candles(
                symbol=symbol, market=market, timeframe="1m", limit=candle_limit,
            )
            candles, gaps = payload.get("candles") or [], payload.get("gaps") or {}
            missing = gaps.get("missingBars", 0)
            runs = gaps.get("runs", 0)
            enough = len(candles) >= candle_limit
            row.update({
                "provider_symbol": payload.get("provider_symbol"),
                "candles_received": len(candles),
                "gap_runs": runs, "missing_bars": missing,
                "signal_data_eligible": payload.get("status") == "SUCCESS" and enough and runs == 0 and missing == 0,
                "status": "HISTORY_GAPPED" if runs > 0 or missing > 0 else
                    "HISTORY_CONTIGUOUS" if enough else
                    "INSUFFICIENT_HISTORY" if candles else "NO_HISTORICAL_CANDLES",
            })
        except MarketDataError as exc:
            row["status"], row["error"] = "REQUEST_FAILED", str(exc)
        except Exception as exc:
            row["status"], row["error"] = "UNEXPECTED_ERROR", type(exc).__name__
        results.append(row)
        print(f"  {row['status']}: {row['candles_received']} candles; missing={row['missing_bars']}; eligible={row['signal_data_eligible']}")
        if index < len(candidates):
            await asyncio.sleep(1)

    statuses = [row["status"] for row in results]
    return {
        "application": "SPECTRA-AI", "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Pocket Option", "account_mode": "DEMO", "market_timeframe": "1m",
        "payout_policy": "snapshot_only_not_used_for_asset_discovery_or_history_eligibility",
        "requested_candles_per_asset": candle_limit, "candidate_assets": len(candidates),
        "history_contiguous": statuses.count("HISTORY_CONTIGUOUS"),
        "history_gapped": statuses.count("HISTORY_GAPPED"),
        "insufficient_history": statuses.count("INSUFFICIENT_HISTORY"),
        "no_historical_candles": statuses.count("NO_HISTORICAL_CANDLES"),
        "unexpected_errors": statuses.count("UNEXPECTED_ERROR"),
        "request_failed": statuses.count("REQUEST_FAILED"),
        "signal_data_eligible": sum(row["signal_data_eligible"] for row in results),
        "research_only": True, "trading_enabled": False, "orders_placed": False,
        "assets": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    # Deprecated compatibility flag: accepted for old workflow invocations,
    # but intentionally ignored because payout is dynamic.
    parser.add_argument("--minimum-payout", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--candles", type=int, default=500)
    parser.add_argument("--output-dir", default="artifacts/dynamic-asset-audit")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 30:
        parser.error("--timeout must be between 1 and 30 seconds")
    if not 60 <= args.candles <= 500:
        parser.error("--candles must be between 60 and 500")

    report = asyncio.run(run_audit(args.timeout, args.candles))
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "dynamic_asset_history_audit.json"
    csv_path = output / "dynamic_asset_history_audit.csv"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    fields = list(report["assets"][0].keys()) if report["assets"] else [
        "symbol", "name", "market", "asset_type", "payout_percent", "payout_verified",
        "payout_snapshot_at", "sdk_symbol_declared", "status", "candles_received",
        "gap_runs", "missing_bars", "signal_data_eligible", "provider_symbol", "error",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(report["assets"])

    print("DYNAMIC POCKET OPTION DEMO ASSET AUDIT COMPLETE")
    for label, key in [
        ("Candidates", "candidate_assets"), ("Contiguous history", "history_contiguous"),
        ("Gapped history", "history_gapped"), ("Insufficient history", "insufficient_history"),
        ("No historical candles", "no_historical_candles"), ("Unexpected errors", "unexpected_errors"),
        ("Request failures", "request_failed"), ("Signal-data eligible", "signal_data_eligible"),
    ]:
        print(f"{label}: {report[key]}")
    print(f"JSON: {json_path}")
    print(f"CSV: {csv_path}")
    print("Payout is snapshot context only; no fixed payout filter.")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0 if report["candidate_assets"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

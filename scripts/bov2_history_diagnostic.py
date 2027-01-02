"""Read-only DEMO diagnostic for paginated BinaryOptionsToolsV2 candle history."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import hashlib
from datetime import datetime, timezone
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_TARGETS = (
    ("EURGBP_otc", "OTC"),
    ("AEDCNY_otc", "OTC"),
    ("#AAPL_otc", "OTC"),
    ("SOL-USD_otc", "OTC"),
)
TIMEFRAME_SECONDS = 60
PAGE_CANDLES = 140
PAGE_OVERLAP = 2
MAX_CANDLE_REQUEST = 3000


def validate_candle_limit(value: int) -> int:
    """Accept the published workflow depths while bounding request size."""
    if not 60 <= value <= MAX_CANDLE_REQUEST:
        raise ValueError(f"--candles must be between 60 and {MAX_CANDLE_REQUEST}.")
    return value


def parse_targets(value: str) -> list[tuple[str, str]]:
    targets = []
    for item in value.split(","):
        parts = item.strip().rsplit("@", 1)
        if len(parts) != 2 or not parts[0].strip():
            raise ValueError("Targets must use SYMBOL@OTC or SYMBOL@NORMAL.")
        symbol, market = parts[0].strip(), parts[1].strip().upper()
        if market not in {"OTC", "NORMAL"}:
            raise ValueError("Market must be OTC or NORMAL.")
        if not re.fullmatch(r"[A-Za-z0-9#_-]{1,40}", symbol):
            raise ValueError("Invalid provider symbol.")
        if market == "OTC" and not symbol.lower().endswith("_otc"):
            raise ValueError("OTC symbols must include the _otc suffix.")
        if market == "NORMAL" and symbol.lower().endswith("_otc"):
            raise ValueError("NORMAL symbols cannot include the _otc suffix.")
        pair = (symbol, market)
        if pair not in targets:
            targets.append(pair)
    if not targets:
        raise ValueError("At least one target is required.")
    return targets


def build_bov2_ssid(session: str, uid: str) -> str:
    """Build the Socket.IO auth envelope BOV2 requires from stored secrets."""
    session, uid = session.strip(), uid.strip()
    if session.startswith("42["):
        return session
    if not uid.isdigit() or int(uid) <= 0:
        raise ValueError("PO_UID must be configured as a positive numeric user ID.")
    auth = {
        "session": session, "isDemo": 1, "uid": int(uid), "platform": 2,
        "isFastHistory": True, "isOptimized": True,
    }
    return '42["auth",' + json.dumps(auth, separators=(",", ":")) + "]"


def assess_candles(rows, requested: int, timeframe_seconds: int = TIMEFRAME_SECONDS) -> dict:
    if not isinstance(rows, (list, tuple)):
        return {"status": "INVALID_HISTORY", "candles_received": 0, "gap_runs": None,
                "missing_bars": None, "first_timestamp": None, "last_timestamp": None,
                "signal_data_eligible": False}
    timestamps = []
    for row in rows:
        if not isinstance(row, dict):
            return {"status": "INVALID_HISTORY", "candles_received": len(rows),
                    "gap_runs": None, "missing_bars": None, "first_timestamp": None,
                    "last_timestamp": None, "signal_data_eligible": False}
        try:
            value = float(row.get("time", row.get("timestamp")))
        except (TypeError, ValueError, OverflowError):
            return {"status": "INVALID_HISTORY", "candles_received": len(rows),
                    "gap_runs": None, "missing_bars": None, "first_timestamp": None,
                    "last_timestamp": None, "signal_data_eligible": False}
        if not value.is_integer() or value <= 0 or int(value) % timeframe_seconds:
            return {"status": "INVALID_HISTORY", "candles_received": len(rows),
                    "gap_runs": None, "missing_bars": None, "first_timestamp": None,
                    "last_timestamp": None, "signal_data_eligible": False}
        timestamps.append(int(value))
    if len(timestamps) != len(set(timestamps)):
        return {"status": "INVALID_HISTORY", "candles_received": len(rows),
                "gap_runs": None, "missing_bars": None, "first_timestamp": None,
                "last_timestamp": None, "signal_data_eligible": False}
    timestamps.sort()
    gap_runs = missing_bars = 0
    for previous, current in zip(timestamps, timestamps[1:]):
        missing = (current - previous) // timeframe_seconds - 1
        if missing > 0:
            gap_runs += 1
            missing_bars += missing
    count = len(timestamps)
    status = ("HISTORY_GAPPED" if gap_runs else
              "HISTORY_CONTIGUOUS" if count >= requested else
              "INSUFFICIENT_HISTORY" if count else "NO_HISTORICAL_CANDLES")
    return {
        "status": status, "candles_received": count, "gap_runs": gap_runs,
        "missing_bars": missing_bars,
        "first_timestamp": timestamps[0] if timestamps else None,
        "last_timestamp": timestamps[-1] if timestamps else None,
        "signal_data_eligible": status == "HISTORY_CONTIGUOUS",
    }


async def fetch_paginated_candles(client, symbol: str, requested: int,
                                  timeout: float, page_candles: int = PAGE_CANDLES,
                                  overlap: int = PAGE_OVERLAP) -> list[dict]:
    """Fetch overlapping, time-anchored server-history pages and deduplicate by timestamp.

    The high-level candles() method is tick-backed and reaches about 333 M1 bars
    because its 20,000-tick ceiling is roughly 20,000 seconds. The advanced
    endpoint accepts a seconds-wide time window, so request bounded windows
    and walk the end-time anchor backwards. Each endpoint call is one page.
    """
    if page_candles <= overlap or overlap < 0:
        raise ValueError("page_candles must be greater than overlap.")
    server_now = int(await asyncio.wait_for(client.get_server_time(), timeout=timeout))
    latest_closed = (server_now // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS - TIMEFRAME_SECONDS
    step = (page_candles - overlap) * TIMEFRAME_SECONDS
    window = page_candles * TIMEFRAME_SECONDS
    pages_needed = (requested + (page_candles - overlap) - 1) // (page_candles - overlap)
    by_time: dict[int, dict] = {}
    for page_index in range(pages_needed):
        page_end = latest_closed - page_index * step
        rows = await asyncio.wait_for(
            client.get_candles_advanced(
                symbol, TIMEFRAME_SECONDS, offset=window, time=page_end
            ),
            timeout=timeout,
        )
        if not isinstance(rows, (list, tuple)):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_time = row.get("time", row.get("timestamp"))
            try:
                timestamp = int(raw_time)
            except (TypeError, ValueError, OverflowError):
                continue
            if timestamp > 0 and timestamp % TIMEFRAME_SECONDS == 0:
                by_time[timestamp] = row
    return [by_time[timestamp] for timestamp in sorted(by_time)][-requested:]


def targets_from_catalog(catalog: dict) -> list[tuple[str, str]]:
    """Select every active SDK-model-compatible asset, independent of payout."""
    assets = catalog.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Pocket Option catalogue has no valid assets list.")
    targets = []
    seen = set()
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if asset.get("is_active") is not True or asset.get("sdk_model_compatible") is not True:
            continue
        symbol = str(asset.get("symbol") or "").strip()
        market = str(asset.get("market") or "").strip().upper()
        if market not in {"NORMAL", "OTC"} or not symbol:
            continue
        if market == "OTC" and not symbol.lower().endswith("_otc"):
            symbol = f"{symbol}_otc"
        if market == "NORMAL" and symbol.lower().endswith("_otc"):
            continue
        if not re.fullmatch(r"[A-Za-z0-9#_-]{1,40}", symbol):
            continue
        pair = (symbol, market)
        if pair not in seen:
            seen.add(pair)
            targets.append(pair)
    targets.sort(key=lambda item: (item[1], item[0]))
    if not targets:
        raise ValueError("No active SDK-model-compatible assets were found in the DEMO catalogue.")
    return targets


async def run_diagnostic(targets, candle_limit: int, timeout: float,
                         catalogue: dict | None = None,
                         export_candles_dir: str | None = None) -> dict:
    session, uid = os.getenv("PO_SESSION", "").strip(), os.getenv("PO_UID", "").strip()
    if not session:
        raise RuntimeError("PO_SESSION is not configured.")
    if os.getenv("PO_IS_DEMO", "").strip() != "1":
        raise RuntimeError("Refusing diagnostic: PO_IS_DEMO must equal 1.")
    try:
        bov2_ssid = build_bov2_ssid(session, uid)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    try:
        from BinaryOptionsToolsV2 import PocketOptionAsync
    except ImportError as exc:
        raise RuntimeError("BinaryOptionsToolsV2 is not installed.") from exc

    client = PocketOptionAsync(bov2_ssid)
    results = []
    try:
        await asyncio.wait_for(client.wait_for_assets(timeout=min(timeout, 60)), timeout=timeout)
        if client.is_demo() is not True:
            raise RuntimeError("Refusing historical requests: SDK did not confirm DEMO mode.")
        for index, (symbol, market) in enumerate(targets, start=1):
            catalogue_asset = next((item for item in (catalogue or {}).get("assets", [])
                                     if isinstance(item, dict)
                                     and item.get("market") == market
                                     and (item.get("symbol") == symbol
                                          or (market == "OTC" and
                                              f"{item.get('symbol', '')}_otc" == symbol))), {})
            row = {"symbol": symbol, "market": market,
                   "asset_type": catalogue_asset.get("asset_type"),
                   "payout_percent_snapshot": catalogue_asset.get("payout_percent")
                       if catalogue_asset.get("payout_verified") is True else None,
                   "payout_verified_snapshot": catalogue_asset.get("payout_verified") is True,
                   "status": "NOT_TESTED", "candles_received": 0,
                   "gap_runs": None, "missing_bars": None,
                   "first_timestamp": None, "last_timestamp": None,
                   "signal_data_eligible": False, "error": None,
                   "history_method": "time_anchored_advanced_pages"}
            try:
                candles = await asyncio.wait_for(
                    fetch_paginated_candles(client, symbol, candle_limit, timeout),
                    timeout=timeout * 5,
                )
                row.update(assess_candles(candles, candle_limit))
                if export_candles_dir and row["signal_data_eligible"]:
                    export_dir = Path(export_candles_dir)
                    export_dir.mkdir(parents=True, exist_ok=True)
                    identity = hashlib.sha256(f"{market}:{symbol}".encode("utf-8")).hexdigest()[:16]
                    candle_path = export_dir / f"{identity}.json"
                    candle_payload = {
                        "symbol": symbol, "market": market, "timeframe": "1m",
                        "source": "Pocket Option DEMO via BinaryOptionsToolsV2",
                        "history_method": "time_anchored_advanced_pages",
                        "candles": candles,
                    }
                    candle_path.write_text(json.dumps(candle_payload, separators=(",", ":")), encoding="utf-8")
                    row["candle_file"] = str(candle_path)
            except asyncio.TimeoutError:
                row.update({"status": "REQUEST_TIMEOUT", "error": "TimeoutError"})
            except Exception as exc:
                row.update({"status": "REQUEST_FAILED", "error": type(exc).__name__})
            results.append(row)
            print(f"[{index}/{len(targets)}] {symbol}: {row['status']} "
                  f"({row['candles_received']}/{candle_limit}; eligible={row['signal_data_eligible']})")
    finally:
        try:
            await asyncio.wait_for(client.shutdown(), timeout=15)
        except Exception:
            print("SDK shutdown reported an error; diagnostic remains read-only.")

    statuses = [row["status"] for row in results]
    return {
        "application": "SPECTRA-AI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Pocket Option via BinaryOptionsToolsV2",
        "history_method": "time_anchored_advanced_pages",
        "account_mode": "DEMO", "timeframe": "1m",
        "requested_candles_per_asset": candle_limit,
        "catalogue_snapshot_at": (catalogue or {}).get("retrieved_at"),
        "catalogue_total_assets": len((catalogue or {}).get("assets", [])),
        "catalogue_selection_policy": "active_and_sdk_model_compatible_only; payout_not_used",
        "candidate_assets": len(results),
        "history_contiguous": statuses.count("HISTORY_CONTIGUOUS"),
        "history_gapped": statuses.count("HISTORY_GAPPED"),
        "insufficient_history": statuses.count("INSUFFICIENT_HISTORY"),
        "no_historical_candles": statuses.count("NO_HISTORICAL_CANDLES"),
        "invalid_history": statuses.count("INVALID_HISTORY"),
        "request_timeouts": statuses.count("REQUEST_TIMEOUT"),
        "request_failures": statuses.count("REQUEST_FAILED"),
        "signal_data_eligible": sum(item["signal_data_eligible"] for item in results),
        "assets": results, "research_only": True, "trading_enabled": False,
        "orders_placed": False, "raw_prices_recorded": bool(export_candles_dir),
        "candle_export_directory": export_candles_dir,
        "credentials_recorded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", default=",".join(
        f"{symbol}@{market}" for symbol, market in DEFAULT_TARGETS))
    parser.add_argument("--candles", type=int, default=500)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--all-active-assets", action="store_true",
                        help="Discover every active SDK-model-compatible asset from a fresh DEMO catalogue; payout is not a filter.")
    parser.add_argument("--output", default="artifacts/bov2-history-diagnostic/report.json")
    parser.add_argument("--export-candles", default=None,
                        help="Optional directory for raw OHLC JSON exports of contiguous eligible histories.")
    args = parser.parse_args()
    try:
        validate_candle_limit(args.candles)
    except ValueError as exc:
        parser.error(str(exc))
    if not 10 <= args.timeout <= 180:
        parser.error("--timeout must be between 10 and 180 seconds.")
    async def execute():
        if args.all_active_assets:
            from data.pocket_option_catalog import PocketOptionCatalog
            catalogue = await PocketOptionCatalog(timeout=min(args.timeout, 60)).fetch()
            targets = targets_from_catalog(catalogue)
            print(f"Fresh DEMO catalogue: {len(catalogue.get('assets', []))} assets; "
                  f"{len(targets)} active SDK-model-compatible candidates; payout-neutral.")
            return await run_diagnostic(targets, args.candles, args.timeout, catalogue, args.export_candles)
        targets = parse_targets(args.targets)
        return await run_diagnostic(targets, args.candles, args.timeout, export_candles_dir=args.export_candles)

    try:
        report = asyncio.run(execute())
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("BINARYOPTIONSTOOLS V2 DEMO HISTORY DIAGNOSTIC COMPLETE")
    for key in ("candidate_assets", "history_contiguous", "history_gapped",
                "insufficient_history", "no_historical_candles", "invalid_history",
                "request_timeouts", "request_failures", "signal_data_eligible"):
        print(f"{key}: {report[key]}")
    print(f"JSON: {output}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

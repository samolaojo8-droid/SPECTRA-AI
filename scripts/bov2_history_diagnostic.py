"""Read-only DEMO diagnostic for paginated BinaryOptionsToolsV2 candle history.

This isolates the existing BinaryOptionsToolsV2 dependency from the
pocket-option SDK's loadHistoryPeriodFast path. It never imports or calls
order APIs and refuses to continue unless the session reports DEMO mode.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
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
    """Build the Socket.IO auth envelope BOV2 requires from stored secrets.

    SPECTRA stores PO_SESSION as the raw session token (the existing
    pocket-option SDK receives it separately from PO_UID). BOV2 expects the
    complete 42["auth", {...}] Socket.IO packet instead.
    """
    session = session.strip()
    uid = uid.strip()
    if session.startswith("42["):
        # Already a complete provider auth packet; do not double-wrap it.
        return session
    if not uid.isdigit() or int(uid) <= 0:
        raise ValueError("PO_UID must be configured as a positive numeric user ID.")
    auth = {
        "session": session,
        "isDemo": 1,
        "uid": int(uid),
        "platform": 2,
        "isFastHistory": True,
        "isOptimized": True,
    }
    return '42["auth",' + json.dumps(auth, separators=(",", ":")) + "]"


def assess_candles(rows, requested: int, timeframe_seconds: int = 60) -> dict:
    if not isinstance(rows, (list, tuple)):
        return {"status": "INVALID_HISTORY", "candles_received": 0,
                "gap_runs": None, "missing_bars": None, "first_timestamp": None,
                "last_timestamp": None, "signal_data_eligible": False}
    timestamps = []
    for row in rows:
        if not isinstance(row, dict):
            return {"status": "INVALID_HISTORY", "candles_received": len(rows),
                    "gap_runs": None, "missing_bars": None, "first_timestamp": None,
                    "last_timestamp": None, "signal_data_eligible": False}
        raw = row.get("time", row.get("timestamp"))
        try:
            value = float(raw)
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
    gap_runs = 0
    missing_bars = 0
    for previous, current in zip(timestamps, timestamps[1:]):
        missing = (current - previous) // timeframe_seconds - 1
        if missing > 0:
            gap_runs += 1
            missing_bars += missing

    count = len(timestamps)
    status = (
        "HISTORY_GAPPED" if gap_runs or missing_bars else
        "HISTORY_CONTIGUOUS" if count >= requested else
        "INSUFFICIENT_HISTORY" if count else
        "NO_HISTORICAL_CANDLES"
    )
    eligible = status == "HISTORY_CONTIGUOUS"
    return {
        "status": status,
        "candles_received": count,
        "gap_runs": gap_runs,
        "missing_bars": missing_bars,
        "first_timestamp": timestamps[0] if timestamps else None,
        "last_timestamp": timestamps[-1] if timestamps else None,
        "signal_data_eligible": eligible,
    }


async def run_diagnostic(targets, candle_limit: int, timeout: float) -> dict:
    session = os.getenv("PO_SESSION", "").strip()
    uid = os.getenv("PO_UID", "").strip()
    demo_flag = os.getenv("PO_IS_DEMO", "").strip()
    if not session:
        raise RuntimeError("PO_SESSION is not configured.")
    if demo_flag != "1":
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
        # This is a synchronous local-state check on PocketOptionAsync.
        if client.is_demo() is not True:
            raise RuntimeError("Refusing historical requests: SDK did not confirm DEMO mode.")

        for index, (symbol, market) in enumerate(targets, start=1):
            row = {"symbol": symbol, "market": market, "status": "NOT_TESTED",
                   "candles_received": 0, "gap_runs": None, "missing_bars": None,
                   "first_timestamp": None, "last_timestamp": None,
                   "signal_data_eligible": False, "error": None}
            try:
                candles = await asyncio.wait_for(
                    client.candles(symbol, 60, count=candle_limit),
                    timeout=timeout,
                )
                row.update(assess_candles(candles, candle_limit))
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
            # Do not leak SDK shutdown details or session data into CI logs.
            print("SDK shutdown reported an error; diagnostic remains read-only.")

    statuses = [row["status"] for row in results]
    return {
        "application": "SPECTRA-AI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Pocket Option via BinaryOptionsToolsV2",
        "account_mode": "DEMO",
        "timeframe": "1m",
        "requested_candles_per_asset": candle_limit,
        "candidate_assets": len(results),
        "history_contiguous": statuses.count("HISTORY_CONTIGUOUS"),
        "history_gapped": statuses.count("HISTORY_GAPPED"),
        "insufficient_history": statuses.count("INSUFFICIENT_HISTORY"),
        "no_historical_candles": statuses.count("NO_HISTORICAL_CANDLES"),
        "invalid_history": statuses.count("INVALID_HISTORY"),
        "request_timeouts": statuses.count("REQUEST_TIMEOUT"),
        "request_failures": statuses.count("REQUEST_FAILED"),
        "signal_data_eligible": sum(row["signal_data_eligible"] for row in results),
        "assets": results,
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "raw_prices_recorded": False,
        "credentials_recorded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", default=",".join(
        f"{symbol}@{market}" for symbol, market in DEFAULT_TARGETS))
    parser.add_argument("--candles", type=int, default=500)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--output", default="artifacts/bov2-history-diagnostic/report.json")
    args = parser.parse_args()
    if not 60 <= args.candles <= 500:
        parser.error("--candles must be between 60 and 500.")
    if not 10 <= args.timeout <= 180:
        parser.error("--timeout must be between 10 and 180 seconds.")
    try:
        targets = parse_targets(args.targets)
        report = asyncio.run(run_diagnostic(targets, args.candles, args.timeout))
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

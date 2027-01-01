"""Read-only Pocket Option DEMO live-quote smoke test.

Only reports whether a fresh tick was received. Raw prices and credentials are
never written to the report or logs. No order APIs are imported or called.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

# Running ``python scripts/<name>.py`` puts the scripts directory, not the
# repository root, at sys.path[0]. Add the project root so ``data`` imports
# resolve consistently in GitHub Actions and direct CLI execution.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.price_quote import PocketOptionPriceQuote, PriceQuoteError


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
        if len(parts) != 2 or not parts[0].strip() or parts[1].strip().upper() not in {"NORMAL", "OTC"}:
            raise ValueError("Targets must use SYMBOL@NORMAL or SYMBOL@OTC format.")
        targets.append((parts[0].strip(), parts[1].strip().upper()))
    if not targets:
        raise ValueError("At least one quote target is required.")
    return targets


async def run_smoke(targets, timeout: float, max_age: float) -> dict:
    results = []
    for symbol, market in targets:
        row = {
            "symbol": symbol,
            "market": market,
            "status": "NOT_TESTED",
            "provider_symbol": None,
            "quote_age_seconds": None,
            "error": None,
        }
        try:
            quote = await PocketOptionPriceQuote(
                timeout=timeout,
                max_age_seconds=max_age,
            ).get_latest(symbol, market)
            row.update({
                "status": "FRESH_TICK_RECEIVED",
                "provider_symbol": quote.get("provider_symbol"),
                "quote_age_seconds": round(float(quote["age_seconds"]), 3),
            })
        except PriceQuoteError as exc:
            row.update({"status": "NO_FRESH_TICK", "error": str(exc)})
        except Exception as exc:
            row.update({"status": "UNEXPECTED_ERROR", "error": type(exc).__name__})
        results.append(row)
        print(f"{symbol} ({market}): {row['status']}")
        if row["error"]:
            print(f"  Reason: {row['error']}")

    succeeded = sum(row["status"] == "FRESH_TICK_RECEIVED" for row in results)
    return {
        "application": "SPECTRA-AI",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Pocket Option",
        "account_mode": "DEMO",
        "results": results,
        "targets_tested": len(results),
        "fresh_ticks_received": succeeded,
        "failed": len(results) - succeeded,
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
        "raw_prices_recorded": False,
        "credentials_recorded": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--targets",
        default=",".join(f"{symbol}@{market}" for symbol, market in DEFAULT_TARGETS),
    )
    parser.add_argument("--timeout", type=float, default=12)
    parser.add_argument("--max-age", type=float, default=3)
    parser.add_argument("--output", default="artifacts/price-quote-smoke/report.json")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 30:
        parser.error("--timeout must be between 1 and 30 seconds.")
    if not 0.5 <= args.max_age <= 10:
        parser.error("--max-age must be between 0.5 and 10 seconds.")

    try:
        targets = parse_targets(args.targets)
    except ValueError as exc:
        parser.error(str(exc))

    report = asyncio.run(run_smoke(targets, args.timeout, args.max_age))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"Quote smoke complete: {report['fresh_ticks_received']}/"
        f"{report['targets_tested']} fresh ticks."
    )
    print(f"Report: {output}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

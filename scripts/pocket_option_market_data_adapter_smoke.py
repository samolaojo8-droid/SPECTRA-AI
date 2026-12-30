"""Live, read-only integration check for SPECTRA's Pocket Option history adapter.

Uses DEMO credentials only and calls MarketDataClient, the same adapter used by
AnalysisPipeline. It never imports or calls order/trading methods.
"""
import asyncio
import math
import sys
from pathlib import Path

# When this file is executed directly, Python places scripts/ rather than the
# repository root on sys.path. Add the project root so package imports resolve
# consistently in GitHub Actions and other direct-script environments.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient


async def main():
    client = MarketDataClient(timeout=45)
    print("Starting SPECTRA MarketDataClient integration check.")
    print("Account mode: DEMO (enforced by MarketDataClient)")
    result = await client.get_candles(
        symbol="EURUSD",
        market="OTC",
        timeframe="1m",
        limit=100,
    )

    if result.get("status") != "SUCCESS":
        raise RuntimeError("Adapter did not return SUCCESS.")
    if result.get("provider") != "pocket-option":
        raise RuntimeError("Unexpected market-data provider.")
    if result.get("provider_symbol") != "EURUSD_otc":
        raise RuntimeError("Unexpected Pocket Option asset mapping.")
    if result.get("timeframe_seconds") != 60:
        raise RuntimeError("Unexpected candle timeframe.")

    candles = result.get("candles")
    if not isinstance(candles, list) or not candles:
        raise RuntimeError("Adapter returned no candles.")

    previous = 0
    for candle in candles:
        timestamp = candle["time"]
        if timestamp <= previous:
            raise RuntimeError("Candles are not strictly chronological.")
        previous = timestamp
        prices = [candle[key] for key in ("open", "high", "low", "close")]
        if not all(math.isfinite(value) and value > 0 for value in prices):
            raise RuntimeError("Adapter returned invalid OHLC prices.")
        if candle["high"] < max(prices) or candle["low"] > min(prices):
            raise RuntimeError("Adapter returned inconsistent OHLC values.")

    gaps = result.get("gaps") or {}
    print("MARKET DATA ADAPTER TEST: PASS")
    print("Provider:", result["provider"])
    print("Asset:", result["provider_symbol"])
    print("Timeframe:", result["timeframe"])
    print("Candles received:", result["count"])
    print("Gap runs:", gaps.get("runs", 0))
    print("Missing bars:", gaps.get("missingBars", 0))
    print("Signal ready:", bool(result.get("signal_ready")))
    print("Execution:", result.get("execution"))
    print("Trading enabled: false")


if __name__ == "__main__":
    asyncio.run(main())

"""Read-only Pocket Option DEMO -> indicators -> strategy integration check.

Fetches one real DEMO candle batch, then feeds that exact batch through the
production AnalysisPipeline, IndicatorEngine, and StrategyEngine. No order or
execution APIs are imported or called.
"""
import asyncio
import math
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from data.market_data import MarketDataClient
from engine.analysis_pipeline import AnalysisPipeline


class ExistingBatchClient:
    """Supply the already-fetched batch to the real analysis pipeline."""

    def __init__(self, market_data):
        self.market_data = market_data

    async def get_candles(self, **_kwargs):
        return self.market_data


async def main():
    print("Starting SPECTRA Pocket Option DEMO end-to-end analysis check.")
    print("Account mode: DEMO (enforced by MarketDataClient)")
    market_data = await MarketDataClient(timeout=45).get_candles(
        symbol="EURUSD",
        market="OTC",
        timeframe="1m",
        limit=100,
    )

    if market_data.get("status") != "SUCCESS":
        raise RuntimeError("Historical adapter did not return SUCCESS.")
    if market_data.get("provider") != "pocket-option":
        raise RuntimeError("Unexpected market-data provider.")
    if market_data.get("provider_symbol") != "EURUSD_otc":
        raise RuntimeError("Unexpected Pocket Option asset mapping.")
    if market_data.get("timeframe_seconds") != 60:
        raise RuntimeError("Unexpected candle timeframe.")

    candles = market_data.get("candles")
    if not isinstance(candles, list) or len(candles) < 60:
        raise RuntimeError("Fewer than 60 valid candles were returned.")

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

    gaps = market_data.get("gaps") or {}
    if gaps.get("runs", 0) != 0 or gaps.get("missingBars", 0) != 0:
        raise RuntimeError("Market data contains missing candle intervals.")

    # Reuse the exact provider response: no second request and no mock
    # indicators/strategy. The production analysis components run below.
    pipeline = AnalysisPipeline(
        market_data_client=ExistingBatchClient(market_data)
    )
    analysis = await pipeline.analyze(
        symbol="EURUSD",
        market="OTC",
        timeframe="1m",
        limit=100,
    )

    if analysis.get("status") != "SUCCESS":
        raise RuntimeError("Analysis pipeline did not complete successfully.")
    if analysis.get("candles_analyzed") != len(candles):
        raise RuntimeError("Analysis pipeline candle count does not match input.")
    if analysis.get("provider") != "pocket-option":
        raise RuntimeError("Analysis pipeline lost provider metadata.")
    if analysis.get("execution") != "MANUAL_ONLY":
        raise RuntimeError("Unexpected execution mode.")
    if analysis.get("signal") not in {"BUY", "SELL", "WAIT"}:
        raise RuntimeError("Analysis pipeline returned an invalid signal.")
    if not isinstance(analysis.get("indicators"), dict):
        raise RuntimeError("Indicator output is missing.")
    if not isinstance(analysis.get("strategy"), dict):
        raise RuntimeError("Strategy output is missing.")

    score = float(analysis.get("score", 0))
    if not math.isfinite(score) or not 0 <= score <= 100:
        raise RuntimeError("Strategy score is invalid.")

    print("POCKET OPTION MARKET DATA: PASS")
    print("Provider:", market_data["provider"])
    print("Asset:", market_data["provider_symbol"])
    print("Timeframe:", market_data["timeframe"])
    print("Candles received:", len(candles))
    print("Gap runs:", gaps.get("runs", 0))
    print("Missing bars:", gaps.get("missingBars", 0))
    print("INDICATOR ENGINE: PASS")
    print("Indicators:", ", ".join(sorted(analysis["indicators"].keys())))
    print("STRATEGY ENGINE: PASS")
    print("Signal:", analysis["signal"])
    print("Score:", analysis["score"])
    print("Qualified:", bool(analysis.get("qualified")))
    print("Candles analyzed:", analysis["candles_analyzed"])
    print("Execution:", analysis["execution"])
    print("Trading enabled: false")
    print("END-TO-END ANALYSIS TEST: PASS")


if __name__ == "__main__":
    asyncio.run(main())

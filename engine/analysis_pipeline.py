import logging

import pandas as pd

from data.market_data import MarketDataClient, MarketDataError
from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine


logger = logging.getLogger("SPECTRA.PIPELINE")


class AnalysisPipeline:

    def __init__(
        self,
        market_data_client=None,
        indicator_engine=None,
        strategy_engine=None,
    ):
        self.market_data = market_data_client
        self.indicators = indicator_engine or IndicatorEngine()
        self.strategy = strategy_engine or StrategyEngine()

    async def analyze(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
    ):
        try:
            # Select the verified Pocket Option demo source for OTC.
            # NORMAL remains on OTCharts until its alternate source is verified.
            data_client = self.market_data
            if data_client is None:
                if str(market).strip().upper() == "OTC":
                    from data.pocket_option_market_data import (
                        PocketOptionMarketDataClient,
                    )
                    data_client = PocketOptionMarketDataClient()
                else:
                    data_client = MarketDataClient()

            market_data = await data_client.get_candles(
                symbol=symbol,
                market=market,
                timeframe=timeframe,
                limit=limit,
            )
            candles = market_data["candles"]

            if len(candles) < 60:
                raise MarketDataError("Insufficient candles for analysis.")

            # Support both legacy gap lists and provider gap summaries.
            gaps = market_data.get("gaps") or {}
            if isinstance(gaps, dict):
                missing_bars = gaps.get("missingBars", 0)
                has_gaps = (
                    isinstance(missing_bars, bool)
                    or not isinstance(missing_bars, int)
                    or missing_bars > 0
                )
            else:
                has_gaps = bool(gaps)

            if has_gaps:
                return self._rejected_result(
                    market_data,
                    "Missing candles detected in market data.",
                )

            dataframe = pd.DataFrame(candles)
            indicator_result = self.indicators.analyze(dataframe)
            strategy_result = self.strategy.analyze(
                dataframe,
                indicator_result,
            )

            qualified = (
                strategy_result.get("qualified", False)
                and strategy_result.get("score", 0) >= self.strategy.MIN_SCORE
            )
            signal = strategy_result.get("signal", "WAIT")
            if not qualified:
                signal = "WAIT"

            return {
                "status": "SUCCESS",
                "symbol": market_data["symbol"],
                "market": market_data["market"],
                "timeframe": market_data["timeframe"],
                "provider": market_data["provider"],
                "retrieved_at": market_data["retrieved_at"],
                "signal": signal,
                "score": strategy_result.get("score", 0),
                "qualified": qualified,
                "indicators": indicator_result,
                "strategy": strategy_result,
                "candles_analyzed": len(candles),
                "signal_ready": qualified,
                "execution": "MANUAL_ONLY",
            }

        except MarketDataError:
            raise
        except (ValueError, KeyError, TypeError) as exc:
            logger.exception("Analysis validation failed for %s", symbol)
            raise MarketDataError(
                f"Analysis validation failed: {exc}"
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected analysis error for %s", symbol)
            raise MarketDataError(
                "Unexpected analysis pipeline failure."
            ) from exc

    @staticmethod
    def _rejected_result(market_data, reason):
        return {
            "status": "REJECTED",
            "symbol": market_data.get("symbol"),
            "market": market_data.get("market"),
            "timeframe": market_data.get("timeframe"),
            "signal": "NO TRADE",
            "score": 0,
            "qualified": False,
            "reason": reason,
            "candles_analyzed": market_data.get("count", 0),
            "signal_ready": False,
            "execution": "MANUAL_ONLY",
        }

import logging

import pandas as pd

from data.market_data import MarketDataClient, MarketDataError
from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine
from engine.seven_component_strategy import SevenComponentStrategyEngine
from research.trade_autopsy import build_trade_snapshot


logger = logging.getLogger("SPECTRA.PIPELINE")


class AnalysisPipeline:

    def __init__(
        self,
        market_data_client=None,
        indicator_engine=None,
        strategy_engine=None,
    ):
        self.market_data = (
            market_data_client or MarketDataClient()
        )

        self.indicators = (
            indicator_engine or IndicatorEngine()
        )

        self.strategy = (
            strategy_engine or StrategyEngine()
        )

    async def analyze(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
        include_research=False,
    ):

        try:

            # STEP 1: Retrieve market candles
            market_data = await self.market_data.get_candles(
                symbol=symbol,
                market=market,
                timeframe=timeframe,
                limit=limit,
            )

            candles = market_data["candles"]

            # STEP 2: Validate candle quantity
            if len(candles) < 60:
                raise MarketDataError(
                    "Insufficient candles for analysis."
                )

            # STEP 3: Reject incomplete market history.
            # The provider reports gap metadata as a dictionary even when
            # there are zero gaps; an empty-gap dictionary is not a rejection.
            gaps = market_data.get("gaps") or {}
            if isinstance(gaps, dict):
                has_gaps = (
                    int(gaps.get("runs", 0)) > 0
                    or int(gaps.get("missingBars", 0)) > 0
                )
            else:
                has_gaps = bool(gaps)

            if has_gaps:
                return self._rejected_result(
                    market_data,
                    "Missing candles detected in market data.",
                )

            # STEP 4: Convert candles to DataFrame
            dataframe = pd.DataFrame(candles)

            # STEP 5: Calculate technical indicators
            indicator_result = self.indicators.analyze(
                dataframe
            )

            # STEP 6: Evaluate trading strategy
            strategy_result = self.strategy.analyze(
                dataframe,
                indicator_result,
            )

            research_result = None
            diagnostic_snapshot = None
            if include_research:
                try:
                    diagnostic_snapshot = build_trade_snapshot(
                        candles, indicator_result, strategy_result
                    )
                except (KeyError, TypeError, ValueError, ArithmeticError):
                    logger.exception("Point-in-time diagnostic snapshot failed for %s", symbol)
                    diagnostic_snapshot = {
                        "available": False,
                        "reason": "DIAGNOSTIC_SNAPSHOT_CALCULATION_FAILED",
                    }
                extended_indicators = self.indicators.analyze_extended(dataframe)
                research_result = SevenComponentStrategyEngine.analyze(
                    dataframe,
                    extended_indicators,
                )

            # STEP 7: Determine signal readiness
            qualified = (
                strategy_result.get("qualified", False)
                and strategy_result.get("score", 0)
                >= self.strategy.MIN_SCORE
            )

            signal = strategy_result.get(
                "signal",
                "WAIT",
            )

            if not qualified:
                signal = "WAIT"

            # STEP 8: Return complete analysis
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
                **({"diagnostics": diagnostic_snapshot} if include_research else {}),

                **({"seven_component_research": research_result} if include_research else {}),

                "candles_analyzed": len(candles),

                "signal_ready": qualified,

                "execution": "MANUAL_ONLY",
            }

        except MarketDataError:
            raise

        except (ValueError, KeyError, TypeError) as exc:

            logger.exception(
                "Analysis validation failed for %s",
                symbol,
            )

            raise MarketDataError(
                f"Analysis validation failed: {exc}"
            ) from exc

        except Exception as exc:

            logger.exception(
                "Unexpected analysis error for %s",
                symbol,
            )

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

            "candles_analyzed": market_data.get(
                "count", 0
            ),

            "signal_ready": False,
            "execution": "MANUAL_ONLY",
        }
import logging
import math

from numbers import Real

from engine.analysis_pipeline import AnalysisPipeline
from data.market_data import MarketDataClient, MarketDataError


logger = logging.getLogger("SPECTRA.ASSET_SELECTOR")


class AssetSelector:
    """
    Automatically scans market assets and selects
    the highest-scoring qualified analysis.

    This module is for market research and signal
    generation only.

    It does not execute trades.
    """

    def __init__(
        self,
        market_data_client=None,
        analysis_pipeline=None,
        max_assets=10,
        minimum_score=80,
    ):

        # ----------------------------------------------------
        # CONFIGURATION VALIDATION
        # ----------------------------------------------------

        if (
            isinstance(max_assets, bool)
            or not isinstance(max_assets, int)
            or max_assets < 1
        ):
            raise ValueError(
                "max_assets must be a positive integer."
            )

        if (
            isinstance(minimum_score, bool)
            or not isinstance(minimum_score, Real)
            or not math.isfinite(minimum_score)
            or not 0 <= minimum_score <= 100
        ):
            raise ValueError(
                "minimum_score must be a number between 0 and 100."
            )

        self.max_assets = max_assets
        self.minimum_score = minimum_score

        # ----------------------------------------------------
        # DEPENDENCIES
        # ----------------------------------------------------

        self.market_data = (
            market_data_client
            if market_data_client is not None
            else MarketDataClient()
        )

        self.pipeline = (
            analysis_pipeline
            if analysis_pipeline is not None
            else AnalysisPipeline(
                market_data_client=self.market_data
            )
        )

    # ========================================================
    # SYMBOL NORMALIZATION
    # ========================================================

    @staticmethod
    def normalize_symbols(response):
        """
        Convert provider symbol responses into a clean,
        unique list of symbols.
        """

        if not isinstance(response, list):

            raise MarketDataError(
                "Invalid market symbols response."
            )

        symbols = []

        for item in response:

            if isinstance(item, str):

                symbol = item

            elif isinstance(item, dict):

                symbol = (
                    item.get("symbol")
                    or item.get("name")
                    or item.get("ticker")
                )

            else:

                continue

            if (
                isinstance(symbol, str)
                and symbol.strip()
            ):

                symbols.append(
                    symbol.strip()
                )

        # Remove duplicates while preserving order.
        return list(dict.fromkeys(symbols))

    # ========================================================
    # ANALYSIS RESULT VALIDATION
    # ========================================================

    @staticmethod
    def validate_analysis_result(
        result,
        expected_symbol,
    ):
        """
        Validate an analysis result before it enters
        the asset ranking process.
        """

        if not isinstance(result, dict):

            return False

        # Only successful pipeline analyses are accepted.
        if result.get("status") != "SUCCESS":

            return False

        # Verify the result belongs to the requested asset.
        if result.get("symbol") != expected_symbol:

            return False

        # Validate score.
        score = result.get("score")

        if (
            isinstance(score, bool)
            or not isinstance(score, Real)
        ):

            return False

        if not math.isfinite(score):

            return False

        if not 0 <= score <= 100:

            return False

        # Validate signal.
        signal = result.get("signal")

        if signal not in (
            "BUY",
            "SELL",
            "WAIT",
        ):

            return False

        # Qualification must be an actual Boolean.
        if not isinstance(
            result.get("qualified"),
            bool,
        ):

            return False

        return True

    # ========================================================
    # ASSET SELECTION
    # ========================================================

    async def select_asset(
        self,
        market="NORMAL",
        timeframe="1m",
        limit=300,
    ):
        """
        Scan market assets and return the highest-scoring
        qualified candidate.

        Possible statuses:

        NO_ASSETS
        ANALYSIS_FAILED
        NO_QUALIFIED_ASSET
        SELECTED
        """

        # ----------------------------------------------------
        # FETCH MARKET SYMBOLS
        # ----------------------------------------------------

        raw_symbols = await self.market_data.get_symbols(
            market
        )

        symbols = self.normalize_symbols(
            raw_symbols
        )

        if not symbols:

            logger.warning(
                "No valid symbols available for %s market.",
                market,
            )

            return {
                "status": "NO_ASSETS",
                "signal": "NO TRADE",
                "qualified": False,
                "reason": (
                    "No valid market symbols available."
                ),
            }

        # ----------------------------------------------------
        # APPLY SCAN LIMIT
        # ----------------------------------------------------

        candidates = symbols[:self.max_assets]

        results = []

        failed_assets = []

        # ----------------------------------------------------
        # ANALYZE EACH ASSET
        # ----------------------------------------------------

        for symbol in candidates:

            try:

                result = await self.pipeline.analyze(
                    symbol=symbol,
                    market=market,
                    timeframe=timeframe,
                    limit=limit,
                )

                # --------------------------------------------
                # VALIDATE ANALYSIS RESULT
                # --------------------------------------------

                if not self.validate_analysis_result(
                    result,
                    symbol,
                ):

                    logger.warning(
                        "Invalid analysis result for %s. Skipping.",
                        symbol,
                    )

                    failed_assets.append(symbol)

                    continue

                results.append(result)

                logger.info(
                    "Analyzed %s | Signal: %s | Score: %s",
                    symbol,
                    result["signal"],
                    result["score"],
                )

            except MarketDataError as exc:

                logger.warning(
                    "Market data failure for %s: %s",
                    symbol,
                    exc,
                )

                failed_assets.append(symbol)

            except Exception:

                logger.exception(
                    "Unexpected error analyzing %s",
                    symbol,
                )

                failed_assets.append(symbol)

        # ----------------------------------------------------
        # HANDLE COMPLETE ANALYSIS FAILURE
        # ----------------------------------------------------

        if not results:

            return {
                "status": "ANALYSIS_FAILED",
                "signal": "NO TRADE",
                "qualified": False,
                "reason": (
                    "No assets could be analyzed successfully."
                ),
                "assets_examined": len(candidates),
                "assets_analysed": 0,
                "failed_assets": failed_assets,
            }

        # ----------------------------------------------------
        # RANK ANALYSIS RESULTS
        # ----------------------------------------------------

        results.sort(
            key=lambda item: item["score"],
            reverse=True,
        )

        # ----------------------------------------------------
        # FILTER QUALIFIED SIGNALS
        # ----------------------------------------------------

        qualified = [

            result

            for result in results

            if (
                result["qualified"] is True

                and result["score"] >= self.minimum_score

                and result["signal"] in (
                    "BUY",
                    "SELL",
                )
            )

        ]

        # ----------------------------------------------------
        # NO QUALIFIED ASSET
        # ----------------------------------------------------

        if not qualified:

            best = results[0]

            logger.info(
                "No asset passed qualification. "
                "Best candidate: %s | Score: %s",
                best["symbol"],
                best["score"],
            )

            return {
                "status": "NO_QUALIFIED_ASSET",
                "signal": "NO TRADE",
                "qualified": False,

                "best_candidate": best,

                "reason": (
                    "No analyzed asset met the "
                    "minimum qualification requirements."
                ),

                "assets_examined": len(candidates),
                "assets_analysed": len(results),
                "failed_assets": failed_assets,
            }

        # ----------------------------------------------------
        # SELECT HIGHEST-SCORING QUALIFIED ASSET
        # ----------------------------------------------------

        selected = qualified[0]

        logger.info(
            "Selected asset: %s | Signal: %s | Score: %s",
            selected["symbol"],
            selected["signal"],
            selected["score"],
        )

        return {
            "status": "SELECTED",

            "signal": selected["signal"],

            "qualified": True,

            "score": selected["score"],

            "selected_asset": selected["symbol"],

            "market": selected["market"],

            "timeframe": selected["timeframe"],

            "analysis": selected,

            "assets_examined": len(candidates),

            "assets_analysed": len(results),

            "failed_assets": failed_assets,
        }
import logging

from engine.analysis_pipeline import AnalysisPipeline
from data.market_data import MarketDataClient, MarketDataError


logger = logging.getLogger("SPECTRA.ASSET_SELECTOR")


class AssetSelector:

    def __init__(
        self,
        market_data_client=None,
        analysis_pipeline=None,
        max_assets=10,
        minimum_score=80,
    ):
        self.market_data = (
            market_data_client or MarketDataClient()
        )

        self.pipeline = (
            analysis_pipeline
            or AnalysisPipeline(
                market_data_client=self.market_data
            )
        )

        self.max_assets = max_assets
        self.minimum_score = minimum_score

    @staticmethod
    def normalize_symbols(response):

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
                symbols.append(symbol.strip())

        return list(dict.fromkeys(symbols))

    async def select_asset(
        self,
        market="NORMAL",
        timeframe="1m",
        limit=300,
    ):

        # STEP 1: Retrieve available symbols.
        raw_symbols = await self.market_data.get_symbols(
            market
        )

        symbols = self.normalize_symbols(raw_symbols)

        if not symbols:
            return {
                "status": "NO_ASSETS",
                "signal": "NO TRADE",
                "qualified": False,
                "reason": "No valid market symbols available.",
            }

        # STEP 2: Limit the number of assets examined.
        candidates = symbols[:self.max_assets]

        results = []

        # STEP 3: Analyse assets sequentially.
        for symbol in candidates:

            try:

                result = await self.pipeline.analyze(
                    symbol=symbol,
                    market=market,
                    timeframe=timeframe,
                    limit=limit,
                )

                results.append(result)

            except MarketDataError as exc:

                logger.warning(
                    "Skipping %s: %s",
                    symbol,
                    exc,
                )

            except Exception:

                logger.exception(
                    "Unexpected error analysing %s",
                    symbol,
                )

        if not results:
            return {
                "status": "ANALYSIS_FAILED",
                "signal": "NO TRADE",
                "qualified": False,
                "reason": "No assets could be analysed successfully.",
                "assets_examined": len(candidates),
            }

        # STEP 4: Rank by score.
        results.sort(
            key=lambda item: item.get("score", 0),
            reverse=True,
        )

        # STEP 5: Select only a qualified candidate.
        qualified = [
            result
            for result in results
            if (
                result.get("qualified") is True
                and result.get("score", 0)
                >= self.minimum_score
                and result.get("signal") in ("BUY", "SELL")
            )
        ]

        if not qualified:

            best = results[0]

            return {
                "status": "NO_QUALIFIED_ASSET",
                "signal": "NO TRADE",
                "qualified": False,
                "best_candidate": best,
                "reason": (
                    "No analysed asset met the "
                    "minimum qualification requirements."
                ),
                "assets_examined": len(candidates),
                "assets_analysed": len(results),
            }

        # STEP 6: Return the highest-scoring candidate.
        selected = qualified[0]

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
        }
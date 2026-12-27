import os
import math
import logging

import httpx

from datetime import datetime, timezone


logger = logging.getLogger("SPECTRA.DATA")


class MarketDataError(Exception):
    pass


class MarketDataClient:

    BASE_URL = "https://otcharts.com/v1"

    VENUES = {
        "OTC": "otc",
        "NORMAL": "po_live",
    }

    TIMEFRAMES = {
        "5s": 5,
        "15s": 15,
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
    }

    def __init__(self):

        self.api_key = os.getenv(
            "OTCHARTS_API_KEY", ""
        )

        self.timeout = 15

        if not self.api_key:
            logger.warning(
                "OTCharts API key not configured."
            )

    def _headers(self):

        if not self.api_key:
            raise MarketDataError(
                "OTCHARTS_API_KEY is missing."
            )

        return {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }

    async def _get(self, endpoint, params=None):

        try:

            async with httpx.AsyncClient(
                timeout=self.timeout
            ) as client:

                response = await client.get(
                    f"{self.BASE_URL}/{endpoint}",
                    headers=self._headers(),
                    params=params,
                )

                response.raise_for_status()

                try:
                    data = response.json()
                except ValueError as exc:
                    raise MarketDataError(
                        "Provider returned invalid JSON."
                    ) from exc

                if not isinstance(data, dict):
                    raise MarketDataError(
                        "Provider response must be a JSON object."
                    )

                return data

        except MarketDataError:
            raise

        except httpx.HTTPStatusError as exc:

            raise MarketDataError(
                f"Provider returned HTTP "
                f"{exc.response.status_code}"
            ) from exc

        except httpx.RequestError as exc:

            raise MarketDataError(
                "Market connection failed."
            ) from exc

    async def get_venues(self):

        return await self._get("venues")

    async def get_symbols(self, market="OTC"):

        venue = self.VENUES.get(market.upper())

        if not venue:
            raise MarketDataError(
                "Unsupported market."
            )

        response = await self._get(
            "symbols",
            {"venue": venue},
        )

        symbols = response.get("symbols")

        if not isinstance(symbols, list):
            raise MarketDataError(
                "Invalid symbols response."
            )

        return symbols

    @staticmethod
    def _validate_candle(candle):

        if not isinstance(candle, dict):
            raise MarketDataError(
                "Invalid candle received."
            )

        try:

            timestamp = int(candle["time"])

            prices = {
                "open": float(candle["open"]),
                "high": float(candle["high"]),
                "low": float(candle["low"]),
                "close": float(candle["close"]),
            }

        except (KeyError, TypeError, ValueError, OverflowError):

            raise MarketDataError(
                "Candle contains missing or invalid values."
            )

        if timestamp <= 0:
            raise MarketDataError(
                "Invalid candle timestamp."
            )

        if not all(
            math.isfinite(value)
            for value in prices.values()
        ):
            raise MarketDataError(
                "Candle contains NaN or infinite prices."
            )

        if not all(
            value > 0
            for value in prices.values()
        ):
            raise MarketDataError(
                "Candle prices must be positive."
            )

        if prices["low"] > prices["high"]:
            raise MarketDataError(
                "Candle low exceeds candle high."
            )

        if not (
            prices["low"]
            <= prices["open"]
            <= prices["high"]
        ):
            raise MarketDataError(
                "Invalid candle opening price."
            )

        if not (
            prices["low"]
            <= prices["close"]
            <= prices["high"]
        ):
            raise MarketDataError(
                "Invalid candle closing price."
            )

        return {
            "time": timestamp,
            **prices,
        }

    @staticmethod
    def _detect_gaps(candles, timeframe_seconds):

        gaps = []

        for previous, current in zip(
            candles,
            candles[1:],
        ):

            difference = (
                current["time"] - previous["time"]
            )

            if difference > timeframe_seconds:

                missing = (
                    difference // timeframe_seconds
                ) - 1

                gaps.append({
                    "after": previous["time"],
                    "before": current["time"],
                    "missing_candles": missing,
                    "interval_seconds": difference,
                })

        return gaps

    async def get_candles(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
    ):

        if not isinstance(market, str):
            raise MarketDataError(
                "Invalid market."
            )

        venue = self.VENUES.get(market.upper())

        if not venue:
            raise MarketDataError(
                "Unsupported market."
            )

        if timeframe not in self.TIMEFRAMES:
            raise MarketDataError(
                "Unsupported timeframe."
            )

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 60 <= limit <= 5000
        ):
            raise MarketDataError(
                "Candle limit must be between 60 and 5000."
            )

        if (
            not isinstance(symbol, str)
            or not symbol.strip()
        ):
            raise MarketDataError(
                "Invalid symbol."
            )

        response = await self._get(
            "candles",
            {
                "venue": venue,
                "symbol": symbol.strip(),
                "tf": self.TIMEFRAMES[timeframe],
                "limit": limit,
            },
        )

        raw_candles = response.get("candles")

        if (
            not isinstance(raw_candles, list)
            or not raw_candles
        ):
            raise MarketDataError(
                "No valid candles returned."
            )

        normalized = [
            self._validate_candle(candle)
            for candle in raw_candles
        ]

        normalized.sort(
            key=lambda candle: candle["time"]
        )

        timestamps = [
            candle["time"]
            for candle in normalized
        ]

        if len(timestamps) != len(set(timestamps)):
            raise MarketDataError(
                "Duplicate candle timestamps detected."
            )

        gaps = self._detect_gaps(
            normalized,
            self.TIMEFRAMES[timeframe],
        )

        if gaps:
            logger.warning(
                "%s %s contains %s candle gaps.",
                market.upper(),
                symbol,
                len(gaps),
            )

        return {
            "symbol": symbol.strip(),
            "market": market.upper(),
            "timeframe": timeframe,
            "candles": normalized,
            "count": len(normalized),
            "gaps": gaps,
            "provider": "OTCHARTS",
            "retrieved_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "signal_ready": False,
        }
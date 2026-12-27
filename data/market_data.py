import os
import httpx
import logging

from datetime import datetime, timezone
from typing import Optional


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

                return response.json()

        except httpx.HTTPStatusError as exc:

            raise MarketDataError(
                f"Provider returned HTTP "
                f"{exc.response.status_code}"
            ) from exc

        except httpx.RequestError as exc:

            raise MarketDataError(
                f"Market connection failed: {exc}"
            ) from exc

        except ValueError as exc:

            raise MarketDataError(
                "Invalid provider response."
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

        return response.get("symbols", [])

    async def get_candles(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
    ):

        venue = self.VENUES.get(market.upper())

        if not venue:
            raise MarketDataError(
                "Unsupported market."
            )

        if timeframe not in self.TIMEFRAMES:
            raise MarketDataError(
                "Unsupported timeframe."
            )

        if not 60 <= limit <= 5000:
            raise MarketDataError(
                "Candle limit must be between 60 and 5000."
            )

        if not isinstance(symbol, str) or not symbol:
            raise MarketDataError(
                "Invalid symbol."
            )

        response = await self._get(
            "candles",
            {
                "venue": venue,
                "symbol": symbol,
                "tf": self.TIMEFRAMES[timeframe],
                "limit": limit,
            },
        )

        candles = response.get("candles", [])

        if not candles:
            raise MarketDataError(
                "No candles returned."
            )

        normalized = []

        for candle in candles:

            try:

                item = {
                    "time": int(candle["time"]),
                    "open": float(candle["open"]),
                    "high": float(candle["high"]),
                    "low": float(candle["low"]),
                    "close": float(candle["close"]),
                }

                if not all(
                    isinstance(v, (int, float))
                    for v in item.values()
                ):
                    raise ValueError()

                if item["low"] > item["high"]:
                    raise ValueError()

                if not (
                    item["low"]
                    <= item["open"]
                    <= item["high"]
                ):
                    raise ValueError()

                if not (
                    item["low"]
                    <= item["close"]
                    <= item["high"]
                ):
                    raise ValueError()

                normalized.append(item)

            except (KeyError, TypeError, ValueError):

                raise MarketDataError(
                    "Invalid candle received."
                )

        normalized.sort(
            key=lambda x: x["time"]
        )

        timestamps = [
            candle["time"] for candle in normalized
        ]

        if len(timestamps) != len(set(timestamps)):
            raise MarketDataError(
                "Duplicate candle timestamps detected."
            )

        return {
            "symbol": symbol,
            "market": market.upper(),
            "timeframe": timeframe,
            "candles": normalized,
            "count": len(normalized),
            "gaps": response.get("gaps"),
            "provider": "OTCHARTS",
            "retrieved_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "signal_ready": False,
        }
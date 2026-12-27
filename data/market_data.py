import logging
import math
import os

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx


logger = logging.getLogger("SPECTRA.DATA")


class MarketDataError(Exception):
    pass


class MarketDataClient:

    BASE_URL = "https://otcharts.com/v1"

    VENUES = {
        "OTC": "otc",
        "NORMAL": "forex",
    }

    TIMEFRAMES = {
        "5s": 5,
        "15s": 15,
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
        "10m": 600,
        "15m": 900,
        "30m": 1800,
        "1h": 3600,
        "4h": 14400,
    }

    def __init__(
        self,
        api_key: Optional[str] = None,
        timeout: float = 15.0,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        self.api_key = (
            api_key
            or os.getenv("OTCHARTS_API_KEY", "")
        ).strip()

        self.timeout = timeout
        self.http_client = http_client

    def _validate_configuration(self):

        if not self.api_key:
            raise MarketDataError(
                "OTCHARTS_API_KEY is not configured."
            )

        if self.timeout <= 0:
            raise MarketDataError(
                "Request timeout must be positive."
            )

    @staticmethod
    def _validate_market(market: str) -> str:

        if not isinstance(market, str):
            raise MarketDataError(
                "Market must be a string."
            )

        market = market.strip().upper()

        if market not in MarketDataClient.VENUES:
            raise MarketDataError(
                f"Unsupported market: {market}"
            )

        return market

    @staticmethod
    def _validate_symbol(symbol: str) -> str:

        if not isinstance(symbol, str):
            raise MarketDataError(
                "Symbol must be a string."
            )

        symbol = symbol.strip()

        if not symbol:
            raise MarketDataError(
                "Symbol cannot be empty."
            )

        if len(symbol) > 40:
            raise MarketDataError(
                "Symbol is too long."
            )

        return symbol

    @staticmethod
    def _validate_timeframe(timeframe: str) -> int:

        if not isinstance(timeframe, str):
            raise MarketDataError(
                "Timeframe must be a string."
            )

        timeframe = timeframe.strip().lower()

        if timeframe not in MarketDataClient.TIMEFRAMES:
            raise MarketDataError(
                f"Unsupported timeframe: {timeframe}"
            )

        return MarketDataClient.TIMEFRAMES[timeframe]

    @staticmethod
    def _validate_limit(limit: int) -> int:

        if isinstance(limit, bool) or not isinstance(limit, int):
            raise MarketDataError(
                "Limit must be an integer."
            )

        if not 1 <= limit <= 5000:
            raise MarketDataError(
                "Limit must be between 1 and 5000."
            )

        return limit

    async def _get(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:

        self._validate_configuration()

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "SPECTRA-AI/1.0",
        }

        owns_client = self.http_client is None

        client = self.http_client or httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=False,
        )

        try:

            response = await client.get(
                f"{self.BASE_URL}/{endpoint.lstrip('/')}",
                headers=headers,
                params=params,
            )

            if response.status_code != 200:

                try:
                    body = response.json()

                except ValueError:
                    body = response.text[:300]

                raise MarketDataError(
                    f"OTCharts HTTP {response.status_code}: {body}"
                )

            try:
                data = response.json()

            except ValueError as exc:
                raise MarketDataError(
                    "OTCharts returned invalid JSON."
                ) from exc

            if not isinstance(data, dict):
                raise MarketDataError(
                    "OTCharts returned an unexpected response."
                )

            return data

        except httpx.TimeoutException as exc:

            raise MarketDataError(
                "OTCharts request timed out."
            ) from exc

        except httpx.HTTPError as exc:

            raise MarketDataError(
                "Could not connect to OTCharts."
            ) from exc

        finally:

            if owns_client:
                await client.aclose()

    async def get_venues(self) -> Dict[str, Any]:

        return await self._get("venues")

    async def get_symbols(
        self,
        market: str = "OTC",
    ) -> Dict[str, Any]:

        market = self._validate_market(market)

        venue = self.VENUES[market]

        result = await self._get(
            "symbols",
            params={
                "venue": venue,
            },
        )

        symbols = result.get("symbols")

        if not isinstance(symbols, list):
            raise MarketDataError(
                "Invalid instrument catalogue."
            )

        normalized = []

        for item in symbols:

            if not isinstance(item, dict):
                continue

            symbol = item.get("symbol")

            if not isinstance(symbol, str):
                continue

            normalized.append({
                "symbol": symbol,
                "name": item.get("name", symbol),
                "open": item.get("open"),
                "payout": item.get("payout"),
            })

        return {
            "provider": "OTCHARTS",
            "market": market,
            "venue": venue,
            "count": len(normalized),
            "symbols": normalized,
        }

    async def get_usage(self) -> Dict[str, Any]:

        return await self._get("usage")

    @staticmethod
    def _validate_candle(candle: Dict[str, Any]) -> Dict[str, Any]:

        if not isinstance(candle, dict):
            raise MarketDataError(
                "Invalid candle received."
            )

        required = [
            "time",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]

        for field in required:

            if field not in candle:
                raise MarketDataError(
                    f"Candle is missing {field}."
                )

        try:

            timestamp = int(candle["time"])

            prices = {
                field: float(candle[field])
                for field in (
                    "open",
                    "high",
                    "low",
                    "close",
                )
            }

            volume = float(candle["volume"])

        except (TypeError, ValueError, OverflowError) as exc:

            raise MarketDataError(
                "Candle contains invalid numeric data."
            ) from exc

        values = list(prices.values()) + [volume]

        if not all(math.isfinite(value) for value in values):
            raise MarketDataError(
                "Candle contains non-finite values."
            )

        if timestamp <= 0:
            raise MarketDataError(
                "Invalid candle timestamp."
            )

        if any(value <= 0 for value in prices.values()):
            raise MarketDataError(
                "Candle prices must be positive."
            )

        if volume < 0:
            raise MarketDataError(
                "Candle volume cannot be negative."
            )

        if prices["high"] < max(
            prices["open"],
            prices["close"],
            prices["low"],
        ):
            raise MarketDataError(
                "Invalid candle high."
            )

        if prices["low"] > min(
            prices["open"],
            prices["close"],
            prices["high"],
        ):
            raise MarketDataError(
                "Invalid candle low."
            )

        return {
            "time": timestamp,
            **prices,
            "volume": volume,
        }

    @staticmethod
    def _detect_gaps(
        candles: List[Dict[str, Any]],
        timeframe_seconds: int,
    ) -> Dict[str, int]:

        if len(candles) < 2:
            return {
                "runs": 0,
                "missingBars": 0,
            }

        runs = 0
        missing_bars = 0

        for index in range(1, len(candles)):

            difference = (
                candles[index]["time"]
                - candles[index - 1]["time"]
            )

            if difference <= 0:
                raise MarketDataError(
                    "Candle timestamps are not strictly increasing."
                )

            if difference % timeframe_seconds != 0:
                raise MarketDataError(
                    "Candle timestamps are not aligned to the timeframe."
                )

            missing = (
                difference // timeframe_seconds
            ) - 1

            if missing > 0:
                runs += 1
                missing_bars += missing

        return {
            "runs": runs,
            "missingBars": missing_bars,
        }

    async def get_candles(
        self,
        symbol: str,
        market: str = "OTC",
        timeframe: str = "1m",
        limit: int = 300,
        before: Optional[int] = None,
    ) -> Dict[str, Any]:

        symbol = self._validate_symbol(symbol)

        market = self._validate_market(market)

        timeframe_seconds = self._validate_timeframe(
            timeframe
        )

        limit = self._validate_limit(limit)

        venue = self.VENUES[market]

        params = {
            "venue": venue,
            "symbol": symbol,
            "tf": timeframe_seconds,
            "limit": limit,
        }

        if before is not None:

            if (
                isinstance(before, bool)
                or not isinstance(before, int)
                or before <= 0
            ):
                raise MarketDataError(
                    "Before must be a positive Unix timestamp."
                )

            params["before"] = before

        response = await self._get(
            "candles",
            params=params,
        )

        raw_candles = response.get("candles")

        if not isinstance(raw_candles, list):
            raise MarketDataError(
                "OTCharts returned an invalid candle list."
            )

        candles = [
            self._validate_candle(candle)
            for candle in raw_candles
        ]

        candles.sort(
            key=lambda candle: candle["time"]
        )

        timestamps = [
            candle["time"]
            for candle in candles
        ]

        if len(timestamps) != len(set(timestamps)):
            raise MarketDataError(
                "Duplicate candle timestamps detected."
            )

        calculated_gaps = self._detect_gaps(
            candles,
            timeframe_seconds,
        )

        provider_gaps = response.get("gaps", {})

        if not isinstance(provider_gaps, dict):
            raise MarketDataError(
                "Invalid provider gap information."
            )

        gaps = {
            "runs": int(provider_gaps.get(
                "runs",
                calculated_gaps["runs"],
            )),
            "missingBars": int(provider_gaps.get(
                "missingBars",
                calculated_gaps["missingBars"],
            )),
        }

        if any(value < 0 for value in gaps.values()):
            raise MarketDataError(
                "Invalid provider gap values."
            )

        if gaps != calculated_gaps:
            raise MarketDataError(
                "Provider gap information does not match candle timestamps."
            )

        return {
            "status": "SUCCESS",
            "provider": "OTCHARTS",
            "symbol": response.get("symbol", symbol),
            "market": market,
            "venue": venue,
            "timeframe": timeframe,
            "timeframe_seconds": timeframe_seconds,
            "retrieved_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "count": len(candles),
            "candles": candles,
            "gaps": gaps,
            "signal_ready": (
                len(candles) >= 60
                and gaps["missingBars"] == 0
            ),
            "execution": "MANUAL_ONLY",
        }
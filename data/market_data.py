"""Pocket Option historical market data via BinaryOptionsToolsV2.

This module is strictly read-only. It retrieves demo-account candles and
never exposes order placement or execution methods.
"""
import logging
import math
import os

from datetime import datetime, timezone
from typing import Optional

from BinaryOptionsToolsV2 import PocketOptionAsync


logger = logging.getLogger("SPECTRA.DATA")


class MarketDataError(Exception):
    """Raised when historical market data cannot be retrieved."""


class MarketDataClient:
    PROVIDER = "BinaryOptionsToolsV2"

    TIMEFRAMES = {
        "5s": 5, "15s": 15, "30s": 30,
        "1m": 60, "2m": 120, "3m": 180,
        "5m": 300, "10m": 600, "15m": 900,
        "30m": 1800, "1h": 3600, "4h": 14400,
    }

    def __init__(
        self,
        ssid: Optional[str] = None,
        timeout: float = 30.0,
        client_factory=None,
    ):
        self.ssid = (ssid if ssid is not None else os.getenv("PO_SSID", "")).strip()
        self.timeout = timeout
        self.client_factory = client_factory or PocketOptionAsync

    def _validate_configuration(self):
        if not self.ssid:
            raise MarketDataError("PO_SSID is not configured.")
        if (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise MarketDataError("Timeout must be a positive finite number.")

    @staticmethod
    def _validate_market(market):
        if not isinstance(market, str):
            raise MarketDataError("Invalid market.")
        market = market.strip().upper()
        if market not in {"OTC", "NORMAL"}:
            raise MarketDataError(f"Unsupported market: {market}")
        return market

    @staticmethod
    def _validate_symbol(symbol):
        if not isinstance(symbol, str):
            raise MarketDataError("Invalid symbol.")
        symbol = symbol.strip()
        if not symbol or len(symbol) > 40:
            raise MarketDataError("Invalid symbol.")
        return symbol

    @staticmethod
    def _validate_timeframe(timeframe):
        if not isinstance(timeframe, str):
            raise MarketDataError("Invalid timeframe.")
        timeframe = timeframe.strip().lower()
        if timeframe not in MarketDataClient.TIMEFRAMES:
            raise MarketDataError(f"Unsupported timeframe: {timeframe}")
        return MarketDataClient.TIMEFRAMES[timeframe]

    @staticmethod
    def _validate_limit(limit):
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise MarketDataError("Invalid candle limit.")
        if not 1 <= limit <= 5000:
            raise MarketDataError("Limit must be between 1 and 5000.")
        return limit

    @staticmethod
    def _provider_symbol(symbol, market):
        value = symbol.strip().upper()
        is_otc_suffix = value.endswith("_OTC")
        if market == "OTC":
            base = value[:-4] if is_otc_suffix else value
            return f"{base}_otc"
        if is_otc_suffix:
            raise MarketDataError("An OTC symbol cannot be requested from the NORMAL market.")
        return value

    @staticmethod
    def _validate_candle(candle):
        if not isinstance(candle, dict):
            raise MarketDataError("Invalid candle.")
        timestamp_value = candle.get("time", candle.get("timestamp"))
        required = ("open", "high", "low", "close", "volume")
        if timestamp_value is None or any(key not in candle for key in required):
            raise MarketDataError("Candle is missing required fields.")
        try:
            timestamp_float = float(timestamp_value)
            timestamp = int(timestamp_float)
            prices = {key: float(candle[key]) for key in ("open", "high", "low", "close")}
            volume = float(candle["volume"])
        except (TypeError, ValueError, OverflowError) as exc:
            raise MarketDataError("Invalid candle values.") from exc
        values = list(prices.values()) + [volume]
        if not math.isfinite(timestamp_float) or timestamp_float != timestamp or not all(math.isfinite(v) for v in values):
            raise MarketDataError("Non-finite or non-integral candle values.")
        if timestamp <= 0 or volume < 0:
            raise MarketDataError("Invalid timestamp or volume.")
        if any(value <= 0 for value in prices.values()):
            raise MarketDataError("Candle prices must be positive.")
        if prices["high"] < max(prices["open"], prices["close"], prices["low"]):
            raise MarketDataError("Invalid candle high.")
        if prices["low"] > min(prices["open"], prices["close"], prices["high"]):
            raise MarketDataError("Invalid candle low.")
        return {"time": timestamp, **prices, "volume": volume}

    @staticmethod
    def _detect_gaps(candles, timeframe_seconds):
        runs = 0
        missing_bars = 0
        for previous, current in zip(candles, candles[1:]):
            difference = current["time"] - previous["time"]
            if difference <= 0:
                raise MarketDataError("Candle timestamps are not increasing.")
            if difference % timeframe_seconds != 0:
                raise MarketDataError("Candle timestamps are not timeframe-aligned.")
            missing = difference // timeframe_seconds - 1
            if missing > 0:
                runs += 1
                missing_bars += missing
        return {"runs": runs, "missingBars": missing_bars}

    async def _open_client(self):
        self._validate_configuration()
        client = self.client_factory(self.ssid)
        try:
            await client.wait_for_assets(timeout=self.timeout)
            if not client.is_connected():
                raise MarketDataError("Pocket Option demo data connection is unavailable.")
            if not client.is_ssid_valid():
                raise MarketDataError("Pocket Option demo session is invalid; refresh the demo session.")
            if not client.is_demo():
                raise MarketDataError("Refusing market-data access: the connected account is not DEMO.")
            return client
        except Exception:
            try:
                await client.shutdown()
            except Exception:
                logger.warning("Provider client cleanup failed after initialization error.")
            raise

    async def get_candles(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
        before=None,
    ):
        symbol = self._validate_symbol(symbol)
        market = self._validate_market(market)
        timeframe_seconds = self._validate_timeframe(timeframe)
        limit = self._validate_limit(limit)
        if before is not None and (
            isinstance(before, bool) or not isinstance(before, int) or before <= 0
        ):
            raise MarketDataError("Invalid before timestamp.")

        asset = self._provider_symbol(symbol, market)
        client = None
        try:
            client = await self._open_client()
            raw_candles = await client.candles(
                asset,
                timeframe_seconds,
                count=limit,
                end_time=before,
            )
            if not isinstance(raw_candles, (list, tuple)):
                raise MarketDataError("Provider returned an invalid candle collection.")
            candles = [self._validate_candle(item) for item in raw_candles]
            candles.sort(key=lambda item: item["time"])
            timestamps = [item["time"] for item in candles]
            if len(timestamps) != len(set(timestamps)):
                raise MarketDataError("Duplicate timestamps detected.")
            gaps = self._detect_gaps(candles, timeframe_seconds)
            return {
                "status": "SUCCESS",
                "provider": self.PROVIDER,
                "symbol": symbol,
                "provider_symbol": asset,
                "market": market,
                "timeframe": timeframe,
                "timeframe_seconds": timeframe_seconds,
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "count": len(candles),
                "candles": candles,
                "gaps": gaps,
                "signal_ready": len(candles) >= 60 and gaps["missingBars"] == 0,
                "execution": "MANUAL_ONLY",
            }
        except MarketDataError:
            raise
        except Exception as exc:
            # Do not log or include SSID/session material in exception text.
            logger.warning("Pocket Option historical candle request failed (%s).", type(exc).__name__)
            raise MarketDataError(
                f"BinaryOptionsToolsV2 historical candle request failed ({type(exc).__name__})."
            ) from exc
        finally:
            if client is not None:
                try:
                    await client.shutdown()
                except Exception:
                    logger.warning("Provider client shutdown reported an error.")

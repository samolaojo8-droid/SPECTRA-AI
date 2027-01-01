"""Read-only Pocket Option DEMO historical candle retrieval."""
import asyncio
import logging
import math
import os
import re

from datetime import datetime, timezone
from typing import Optional


logger = logging.getLogger("SPECTRA.DATA")


class MarketDataError(Exception):
    """Raised when historical market data cannot be retrieved."""


class MarketDataClient:
    PROVIDER = "pocket-option"

    TIMEFRAMES = {
        "5s": 5, "15s": 15, "30s": 30,
        "1m": 60, "2m": 120, "3m": 180,
        "5m": 300, "10m": 600, "15m": 900,
        "30m": 1800, "1h": 3600, "4h": 14400,
    }

    def __init__(
        self,
        session: Optional[str] = None,
        uid: Optional[str] = None,
        is_demo: Optional[str] = None,
        timeout: float = 30.0,
        client_factory=None,
    ):
        # Credentials are read only from the explicitly DEMO-scoped variables.
        self.session = (session if session is not None else os.getenv("PO_SESSION", "")).strip()
        self.uid = (uid if uid is not None else os.getenv("PO_UID", "")).strip()
        self.is_demo = (is_demo if is_demo is not None else os.getenv("PO_IS_DEMO", "")).strip()
        self.timeout = timeout
        self.client_factory = client_factory

    def _validate_configuration(self):
        if not self.session:
            raise MarketDataError("PO_SESSION is not configured.")
        if not self.uid or not self.uid.isdigit():
            raise MarketDataError("PO_UID is missing or invalid.")
        if self.is_demo != "1":
            raise MarketDataError("Refusing historical data access: PO_IS_DEMO must equal 1.")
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
        # Pocket Option symbols legitimately include leading # (stocks) and
        # hyphens (some crypto assets), in addition to underscores.
        if (
            not symbol
            or len(symbol) > 40
            or not re.fullmatch(r"[A-Za-z0-9#_-]+", symbol)
            or not any(character.isalnum() for character in symbol)
        ):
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
        # Preserve provider capitalization (for example UKBrent). Only the
        # OTC suffix is normalized to the SDK/provider's canonical spelling.
        value = symbol.strip()
        is_otc_suffix = value.lower().endswith("_otc")
        if market == "OTC":
            base = value[:-4] if is_otc_suffix else value
            return f"{base}_otc"
        if is_otc_suffix:
            raise MarketDataError("An OTC symbol cannot be requested from the NORMAL market.")
        return value

    @staticmethod
    def _enum_value(value):
        return getattr(value, "value", value)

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
            raw_volume = candle["volume"]
            volume = float(raw_volume)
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
        # Volume is a tick count. Integral floats are converted losslessly;
        # fractions and booleans are never rounded or coerced into a count.
        if isinstance(raw_volume, bool) or not volume.is_integer():
            raise MarketDataError("Volume must be a whole number.")
        volume = raw_volume if isinstance(raw_volume, int) else int(volume)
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

        self._validate_configuration()
        provider_symbol = self._provider_symbol(symbol, market)

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.models import (
                Asset,
                AuthorizationData,
                LoadHistoryPeriodRequest,
            )
        except ImportError as exc:
            raise MarketDataError("The pocket-option SDK is not installed.") from exc

        try:
            # Asset is a dynamic StrEnum in pocket-option 0.4.0: its
            # constructor deliberately accepts provider symbols not declared
            # as static enum attributes (including #stocks and new OTC pairs).
            asset = Asset(provider_symbol)
        except (TypeError, ValueError) as exc:
            raise MarketDataError(
                f"Pocket Option SDK cannot represent asset {provider_symbol}."
            ) from exc

        factory = self.client_factory or PocketOptionClient
        client = None
        authenticated = asyncio.Event()
        history_received = asyncio.Event()
        history_result = {"candles": None, "error": None}

        async def on_connect():
            authorization = AuthorizationData.model_validate({
                "session": self.session,
                "isDemo": 1,
                "uid": int(self.uid),
                "platform": 2,
                "isFastHistory": True,
                "isOptimized": True,
            })
            await client.emit.auth(authorization)

        async def on_success_auth(_data):
            authenticated.set()

        async def on_history(data):
            response_asset = self._enum_value(getattr(data, "asset", None))
            requested_asset = self._enum_value(asset)
            response_period = getattr(data, "period", None)
            if str(response_asset) != str(requested_asset) or int(response_period or 0) != timeframe_seconds:
                return

            try:
                rows = getattr(data, "data", None)
                if not isinstance(rows, (list, tuple)):
                    raise MarketDataError("Pocket Option returned an invalid history collection.")

                normalized = []
                for row in rows:
                    item = {
                        "time": getattr(row, "time", None),
                        "open": getattr(row, "open", None),
                        "high": getattr(row, "high", None),
                        "low": getattr(row, "low", None),
                        "close": getattr(row, "close", None),
                        "volume": getattr(row, "volume", None),
                    }
                    normalized.append(self._validate_candle(item))

                normalized.sort(key=lambda item: item["time"])
                timestamps = [item["time"] for item in normalized]
                if len(timestamps) != len(set(timestamps)):
                    raise MarketDataError("Duplicate timestamps detected.")

                history_result["candles"] = normalized[-limit:]
            except Exception as exc:
                history_result["error"] = exc
            finally:
                history_received.set()

        try:
            client = factory()
            client.on.connect(on_connect)
            client.on.success_auth(on_success_auth)
            client.on.load_history_period_fast(on_history)

            await client.connect(Regions.DEMO)
            await asyncio.wait_for(authenticated.wait(), timeout=self.timeout)

            request = LoadHistoryPeriodRequest(
                asset=asset,
                index=None,
                time=float(before if before is not None else int(datetime.now(timezone.utc).timestamp())),
                offset=limit * timeframe_seconds,
                period=timeframe_seconds,
            )
            await client.emit.load_history_period(request)
            await asyncio.wait_for(history_received.wait(), timeout=self.timeout)

            if history_result.get("error") is not None:
                error = history_result["error"]
                if isinstance(error, MarketDataError):
                    raise error
                raise MarketDataError("Pocket Option returned invalid historical candle data.") from error

            candles = history_result["candles"]
            if candles is None:
                raise MarketDataError("Pocket Option did not return historical candles.")

            gaps = self._detect_gaps(candles, timeframe_seconds)
            return {
                "status": "SUCCESS",
                "provider": self.PROVIDER,
                "symbol": symbol,
                "provider_symbol": provider_symbol,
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
        except asyncio.TimeoutError as exc:
            logger.warning("Pocket Option history request timed out.")
            raise MarketDataError("Pocket Option historical candle request timed out.") from exc
        except Exception as exc:
            logger.warning("Pocket Option historical candle request failed (%s).", type(exc).__name__)
            raise MarketDataError(
                f"Pocket Option historical candle request failed ({type(exc).__name__})."
            ) from exc
        finally:
            if client is not None:
                try:
                    await client.shutdown()
                except Exception:
                    logger.warning("Pocket Option client shutdown reported an error.")

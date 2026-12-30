"""Read-only Pocket Option DEMO historical candle provider.

Only EURUSD OTC on the Pocket Option demo feed is enabled because that
asset's authentication, historical candles, and live updates were verified.
"""
import asyncio
import logging
import math
import os
import time
from datetime import datetime, timezone

from data.market_data import MarketDataError


logger = logging.getLogger("SPECTRA.POCKET_OPTION_HISTORY")


class PocketOptionMarketDataClient:
    PROVIDER = "POCKET_OPTION"
    VERIFIED_ASSETS = {"EURUSD_OTC": "EURUSD_otc"}
    TIMEFRAMES = {"1m": 60}

    def __init__(
        self,
        session=None,
        uid=None,
        is_demo=None,
        timeout=35,
        client_factory=None,
        sdk_components=None,
        clock=None,
    ):
        self.session = (session if session is not None else os.getenv("PO_SESSION", "")).strip()
        self.uid = (uid if uid is not None else os.getenv("PO_UID", "")).strip()
        self.is_demo = (is_demo if is_demo is not None else os.getenv("PO_IS_DEMO", "")).strip()
        self.timeout = timeout
        self.client_factory = client_factory
        self.sdk_components = sdk_components
        self.clock = clock or time.time

    def _sdk(self):
        if self.sdk_components is not None:
            return self.sdk_components
        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.models import (
                Asset,
                AuthorizationData,
                LoadHistoryPeriodRequest,
            )
        except ImportError as exc:
            raise MarketDataError(
                "Pocket Option history requires pocket-option==0.4.0 "
                "and Python 3.13+."
            ) from exc
        return {
            "client_factory": self.client_factory or PocketOptionClient,
            "region": Regions.DEMO,
            "asset": Asset.EURUSD_otc,
            "authorization": AuthorizationData,
            "request": LoadHistoryPeriodRequest,\n            "default_init": default_init,
        }

    @staticmethod
    def _number(value, label):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise MarketDataError(f"Invalid Pocket Option candle {label}.") from exc
        if not math.isfinite(number):
            raise MarketDataError(f"Non-finite Pocket Option candle {label}.")
        return number

    @classmethod
    def _validate_candle(cls, item, period):
        try:
            timestamp = int(item.time)
            candle = {
                "time": timestamp,
                "open": cls._number(item.open, "open"),
                "high": cls._number(item.high, "high"),
                "low": cls._number(item.low, "low"),
                "close": cls._number(item.close, "close"),
                "volume": cls._number(item.volume, "volume"),
            }
        except AttributeError as exc:
            raise MarketDataError("Pocket Option returned an incomplete candle.") from exc

        prices = [candle[key] for key in ("open", "high", "low", "close")]
        if timestamp <= 0 or timestamp % period:
            raise MarketDataError("Pocket Option candle timestamp is invalid or unaligned.")
        if any(price <= 0 for price in prices) or candle["volume"] < 0:
            raise MarketDataError("Pocket Option candle contains invalid values.")
        if candle["high"] < max(prices) or candle["low"] > min(prices):
            raise MarketDataError("Pocket Option candle OHLC values are inconsistent.")
        if candle["volume"].is_integer():
            candle["volume"] = int(candle["volume"])
        return candle

    @staticmethod
    def _gaps(candles, period):
        runs = 0
        missing = 0
        for previous, current in zip(candles, candles[1:]):
            delta = current["time"] - previous["time"]
            if delta <= 0 or delta % period:
                raise MarketDataError("Pocket Option candle timestamps are not strictly increasing.")
            count = delta // period - 1
            if count:
                runs += 1
                missing += count
        return {"runs": runs, "missingBars": missing}

    async def get_candles(
        self,
        symbol,
        market="OTC",
        timeframe="1m",
        limit=300,
        before=None,
    ):
        normalized_market = str(market).strip().upper() if isinstance(market, str) else ""
        normalized_symbol = str(symbol).strip().upper() if isinstance(symbol, str) else ""
        normalized_timeframe = str(timeframe).strip().lower() if isinstance(timeframe, str) else ""

        if normalized_market != "OTC":
            raise MarketDataError("Pocket Option provider is currently verified for OTC only.")
        if normalized_symbol not in self.VERIFIED_ASSETS:
            raise MarketDataError(f"Unverified Pocket Option asset: {normalized_symbol}.")
        if normalized_timeframe not in self.TIMEFRAMES:
            raise MarketDataError("Pocket Option provider currently supports verified 1m candles only.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 60 <= limit <= 5000:
            raise MarketDataError("Pocket Option candle limit must be between 60 and 5000.")
        if before is not None:
            raise MarketDataError("Pocket Option historical pagination is not yet enabled.")
        if not self.session or not self.uid or self.is_demo != "1":
            raise MarketDataError("PO_SESSION, PO_UID and PO_IS_DEMO=1 are required.")

        try:
            numeric_uid = int(self.uid)
        except (TypeError, ValueError) as exc:
            raise MarketDataError("PO_UID must be numeric.") from exc
        if self.timeout <= 0:
            raise MarketDataError("Pocket Option history timeout must be positive.")

        sdk = self._sdk()
        client = (self.client_factory or sdk["client_factory"])(logger=True)
        received = asyncio.Event()
        history = {"candles": None}

        authorization = sdk["authorization"].model_validate({
            "session": self.session,
            "isDemo": 1,
            "uid": numeric_uid,
            "platform": 2,
            "isFastHistory": True,
            "isOptimized": True,
        })

        from pocket_option.contrib.default_init import default_init
        default_init(
            client,
            authorization=authorization,
            sub_assets=[sdk["asset"]],
            sub_period=self.TIMEFRAMES[normalized_timeframe],
        )

        @client.on.load_history_period_fast()
        async def on_history(data):
            if str(data.asset) != self.VERIFIED_ASSETS[normalized_symbol]:
                return
            history["candles"] = list(data.data)
            received.set()

        try:
            await client.connect(sdk["region"])
            await asyncio.wait_for(client.authorized_event.wait(), timeout=self.timeout)
            period = self.TIMEFRAMES[normalized_timeframe]
            # The SDK's documented request uses offset in seconds and period in seconds.
            # Request a small buffer so the in-progress candle can be discarded safely.
            await client.emit.load_history_period(
                sdk["request"](
                    asset=sdk["asset"],
                    index=None,
                    time=float(self.clock()),
                    offset=period * (limit + 2),
                    period=period,
                )
            )
            await asyncio.wait_for(received.wait(), timeout=self.timeout)
        except asyncio.TimeoutError as exc:
            raise MarketDataError("Pocket Option historical candle request timed out.") from exc
        except MarketDataError:
            raise
        except Exception as exc:
            raise MarketDataError(
                f"Pocket Option historical data request failed: {type(exc).__name__}: {exc}"
            ) from exc
        finally:
            try:
                await client.disconnect()
            except Exception:
                logger.warning("Pocket Option history disconnect failed.", exc_info=True)

        raw = history["candles"]
        if not raw:
            raise MarketDataError("Pocket Option returned no historical candles.")

        candles = [self._validate_candle(item, period) for item in raw]
        candles.sort(key=lambda row: row["time"])
        deduplicated = {}
        for candle in candles:
            if candle["time"] in deduplicated:
                raise MarketDataError("Pocket Option returned duplicate candle timestamps.")
            deduplicated[candle["time"]] = candle
        candles = list(deduplicated.values())

        # Never treat the still-forming candle as a closed analysis candle.
        now = int(self.clock())
        candles = [row for row in candles if row["time"] + period <= now]
        candles = candles[-limit:]
        if len(candles) < 60:
            raise MarketDataError(
                f"Pocket Option returned only {len(candles)} closed candles; at least 60 are required."
            )

        gaps = self._gaps(candles, period)
        return {
            "status": "SUCCESS",
            "provider": self.PROVIDER,
            "symbol": normalized_symbol,
            "market": "OTC",
            "venue": "pocket_option_demo",
            "timeframe": normalized_timeframe,
            "timeframe_seconds": period,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "count": len(candles),
            "candles": candles,
            "gaps": gaps,
            "signal_ready": len(candles) >= 60 and gaps["missingBars"] == 0,
            "execution": "MANUAL_ONLY",
        }

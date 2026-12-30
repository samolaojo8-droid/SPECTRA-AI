"""Read-only Pocket Option DEMO tick stream adapted into completed candles."""
import asyncio
import logging
import math
import os

from data.candle_builder import CandleBuilder, CandleBuilderError
from data.market_data import MarketDataClient


logger = logging.getLogger("SPECTRA.DATA")


class LiveStreamError(Exception):
    """Raised when the Pocket Option DEMO stream fails."""


class LiveMarketStream:
    PROVIDER = "pocket-option"
    MAX_SYMBOLS_PER_SESSION = 2

    def __init__(self, ssid=None, timeout=45, client_factory=None):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive finite number")
        # ssid is retained as a backwards-compatible constructor argument.
        self.session = (ssid if ssid is not None else os.getenv("PO_SESSION", "")).strip()
        self.uid = os.getenv("PO_UID", "").strip()
        self.is_demo = os.getenv("PO_IS_DEMO", "").strip()
        self.timeout = float(timeout)
        self.client_factory = client_factory
        self.last_status = "idle"

    @staticmethod
    def _normalize_market(market):
        if not isinstance(market, str) or market.strip().upper() not in {"OTC", "NORMAL"}:
            raise ValueError("market must be OTC or NORMAL")
        return market.strip().upper()

    @staticmethod
    def _normalize_symbols(symbols):
        if not isinstance(symbols, (list, tuple, set)) or not symbols:
            raise ValueError("symbols must be a non-empty collection")
        normalized = []
        for symbol in symbols:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Every symbol must be a non-empty string")
            value = symbol.strip().upper()
            if value not in normalized:
                normalized.append(value)
        return normalized

    @staticmethod
    def _asset_name(item):
        value = item.get("asset") if isinstance(item, dict) else getattr(item, "asset", None)
        if value is None:
            raise LiveStreamError("Pocket Option update is missing its asset.")
        value = getattr(value, "value", value)
        return str(value).strip()

    @staticmethod
    def _tick_values(item):
        if isinstance(item, dict):
            timestamp, price = item.get("timestamp"), item.get("value")
        else:
            timestamp = getattr(item, "timestamp", None)
            price = getattr(item, "value", None)
        try:
            timestamp = float(timestamp)
            price = float(price)
        except (TypeError, ValueError, OverflowError) as exc:
            raise LiveStreamError("Pocket Option returned an invalid price update.") from exc
        if not math.isfinite(timestamp) or timestamp <= 0 or not math.isfinite(price) or price <= 0:
            raise LiveStreamError("Pocket Option returned a non-finite or non-positive price update.")
        return timestamp, price

    async def connect(self, symbols, market="NORMAL", params=None):
        if not self.session:
            raise LiveStreamError("PO_SESSION is not configured.")
        if not self.uid or not self.uid.isdigit():
            raise LiveStreamError("PO_UID is missing or invalid.")
        if self.is_demo != "1":
            raise LiveStreamError("Refusing stream: PO_IS_DEMO must be set to 1.")
        market = self._normalize_market(market)
        symbols = self._normalize_symbols(symbols)
        if len(symbols) > self.MAX_SYMBOLS_PER_SESSION:
            raise LiveStreamError("Pocket Option supports at most two subscribed symbols per session.")
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be a dictionary")
        params = dict(params or {})
        timeframe = params.get("timeframe", "1m")
        if not isinstance(timeframe, str) or timeframe.strip().lower() not in CandleBuilder.TIMEFRAMES:
            raise ValueError("Unsupported live candle timeframe")
        timeframe = timeframe.strip().lower()

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.models import Asset, AuthorizationData
        except ImportError as exc:
            raise LiveStreamError("The pocket-option SDK is not installed.") from exc

        factory = self.client_factory or PocketOptionClient
        client = factory()
        queue = asyncio.Queue()
        authenticated = asyncio.Event()
        subscribed = set()
        builders = {symbol: CandleBuilder(symbol, market, timeframe) for symbol in symbols}
        asset_to_symbol = {}
        for symbol in symbols:
            asset_name = f"{symbol}_otc" if market == "OTC" else symbol
            try:
                asset_to_symbol[asset_name] = (symbol, getattr(Asset, asset_name))
            except AttributeError as exc:
                raise LiveStreamError(f"Pocket Option SDK does not support asset {asset_name}.") from exc

        self.last_status = "connecting"

        async def on_connect():
            auth = AuthorizationData.model_validate({
                "session": self.session,
                "isDemo": 1,
                "uid": int(self.uid),
                "platform": 2,
                "isFastHistory": True,
                "isOptimized": True,
            })
            await client.emit.auth(auth)

        async def on_auth(_data):
            try:
                for asset_name, (_, asset) in asset_to_symbol.items():
                    await client.emit.subscribe_to_asset(asset)
                    subscribed.add(asset_name)
                authenticated.set()
            except Exception as exc:
                await queue.put(("error", exc))

        async def on_prices(items):
            if not isinstance(items, (list, tuple)):
                items = [items]
            for item in items:
                try:
                    asset_name = self._asset_name(item)
                    mapping = asset_to_symbol.get(asset_name)
                    if mapping is None:
                        continue
                    symbol, _ = mapping
                    timestamp, price = self._tick_values(item)
                    tick = {
                        "event": "tick",
                        "symbol": symbol,
                        "market": market,
                        "time": timestamp,
                        "price": price,
                    }
                    completed = builders[symbol].add_event(tick)
                    if completed is not None:
                        await queue.put(("candle", completed))
                except (LiveStreamError, CandleBuilderError) as exc:
                    await queue.put(("error", exc))

        async def on_disconnect(*_args):
            await queue.put(("disconnected", None))

        # Register handlers before connecting; the SDK dispatches these callbacks.
        client.on.connect(on_connect)
        client.on.success_auth(on_auth)
        client.on.update_close_value(on_prices)
        client.on.disconnect(on_disconnect)

        try:
            await client.connect(Regions.DEMO)
            await asyncio.wait_for(authenticated.wait(), timeout=self.timeout)
            self.last_status = "connected"
            while True:
                kind, payload = await queue.get()
                if kind == "candle":
                    yield {
                        "event": "candle",
                        "provider": self.PROVIDER,
                        **payload,
                        "complete": True,
                    }
                elif kind == "error":
                    raise LiveStreamError(
                        f"Pocket Option DEMO stream callback failed ({type(payload).__name__})."
                    ) from payload
                elif kind == "disconnected":
                    raise LiveStreamError("Pocket Option DEMO stream disconnected.")
        except asyncio.CancelledError:
            self.last_status = "cancelled"
            raise
        except LiveStreamError:
            self.last_status = "error"
            raise
        except asyncio.TimeoutError as exc:
            self.last_status = "error"
            raise LiveStreamError("Timed out waiting for Pocket Option DEMO authentication.") from exc
        except Exception as exc:
            self.last_status = "error"
            logger.warning("Pocket Option DEMO stream failed (%s).", type(exc).__name__)
            raise LiveStreamError(f"Pocket Option DEMO stream failed ({type(exc).__name__}).") from exc
        finally:
            try:
                await client.disconnect()
            except Exception:
                logger.warning("Pocket Option client disconnect reported an error.")
            if self.last_status not in {"cancelled", "error"}:
                self.last_status = "closed"

"""Read-only Pocket Option candle subscriptions using BinaryOptionsToolsV2."""
import asyncio
import logging
import math
import os

from data.market_data import MarketDataClient


logger = logging.getLogger("SPECTRA.DATA")


class LiveStreamError(Exception):
    """Raised when the Pocket Option candle stream fails."""


class LiveMarketStream:
    PROVIDER = "BinaryOptionsToolsV2"
    MAX_SYMBOLS_PER_SESSION = 2

    def __init__(self, ssid=None, timeout=45, client_factory=None):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive finite number")
        self.ssid = (ssid if ssid is not None else os.getenv("PO_SSID", "")).strip()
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
    def _normalize_candle(payload, symbol, market, timeframe):
        if not isinstance(payload, dict):
            raise LiveStreamError("Provider candle must be an object")
        try:
            candle = MarketDataClient._validate_candle(payload)
        except Exception as exc:
            raise LiveStreamError("Provider returned an invalid OHLCV candle") from exc
        closed = payload.get("is_closed", payload.get("complete", True))
        if not isinstance(closed, bool):
            raise LiveStreamError("Provider candle completion flag is invalid")
        if not closed:
            return None
        return {
            "event": "candle",
            "provider": LiveMarketStream.PROVIDER,
            "symbol": symbol,
            "market": market,
            "timeframe": timeframe,
            "time": candle["time"],
            "open": candle["open"],
            "high": candle["high"],
            "low": candle["low"],
            "close": candle["close"],
            "volume": candle["volume"],
            "complete": True,
        }

    async def connect(self, symbols, market="NORMAL", params=None):
        if not self.ssid:
            raise LiveStreamError("PO_SSID is not configured.")
        market = self._normalize_market(market)
        symbols = self._normalize_symbols(symbols)
        if len(symbols) > self.MAX_SYMBOLS_PER_SESSION:
            raise LiveStreamError("BinaryOptionsToolsV2 supports at most two subscribed symbols per session.")
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be a dictionary")
        params = dict(params or {})
        timeframe = params.get("timeframe", "1m")
        if not isinstance(timeframe, str) or timeframe.strip().lower() not in MarketDataClient.TIMEFRAMES:
            raise ValueError("Unsupported stream timeframe")
        timeframe = timeframe.strip().lower()

        factory = self.client_factory
        if factory is None:
            from BinaryOptionsToolsV2 import PocketOptionAsync
            factory = PocketOptionAsync

        client = None
        subscriptions = {}
        pending = {}
        self.last_status = "connecting"
        try:
            client = factory(self.ssid)
            await client.wait_for_assets(timeout=self.timeout)
            if not client.is_connected():
                raise LiveStreamError("Pocket Option data connection is unavailable.")
            if not client.is_ssid_valid():
                raise LiveStreamError("Pocket Option demo session is invalid.")
            if not client.is_demo():
                raise LiveStreamError("Refusing stream: connected account is not DEMO.")

            for symbol in symbols:
                asset = MarketDataClient._provider_symbol(symbol, market)
                subscriptions[symbol] = await client.subscribe_symbol(asset)

            for symbol, subscription in subscriptions.items():
                pending[asyncio.create_task(subscription.__anext__())] = symbol

            self.last_status = "connected"
            while pending:
                done, _ = await asyncio.wait(pending.keys(), return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    symbol = pending.pop(task)
                    try:
                        payload = task.result()
                    except StopAsyncIteration:
                        continue
                    candle = self._normalize_candle(payload, symbol, market, timeframe)
                    if candle is not None:
                        yield candle
                    pending[asyncio.create_task(subscriptions[symbol].__anext__())] = symbol
        except asyncio.CancelledError:
            self.last_status = "cancelled"
            raise
        except LiveStreamError:
            self.last_status = "error"
            raise
        except Exception as exc:
            self.last_status = "error"
            logger.warning("Pocket Option live candle stream failed (%s).", type(exc).__name__)
            raise LiveStreamError(f"BinaryOptionsToolsV2 live candle stream failed ({type(exc).__name__}).") from exc
        finally:
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if client is not None:
                for symbol in subscriptions:
                    try:
                        await client.unsubscribe(MarketDataClient._provider_symbol(symbol, market))
                    except Exception:
                        logger.debug("Provider unsubscribe failed for a symbol.")
                try:
                    await client.shutdown()
                except Exception:
                    logger.warning("Provider client shutdown reported an error.")
            if self.last_status not in {"cancelled", "error"}:
                self.last_status = "closed"

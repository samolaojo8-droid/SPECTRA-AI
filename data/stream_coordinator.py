"""Coordinates direct closed-candle subscriptions from the market provider.

No synthetic ticks or locally manufactured candles are created here.
"""
import asyncio
import logging
import math

from collections.abc import AsyncIterator
from typing import Any, Optional

from data.live_stream import LiveMarketStream, LiveStreamError
from data.market_data import MarketDataClient


logger = logging.getLogger("SPECTRA.STREAM_COORDINATOR")


class StreamCoordinatorError(Exception):
    """Raised when stream coordination fails."""


class CandleRejectedError(StreamCoordinatorError):
    """Raised when a single candle fails validation."""


class StreamCoordinator:
    def __init__(
        self,
        stream: Optional[LiveMarketStream] = None,
        market: str = "NORMAL",
        timeframe: str = "1m",
        max_reconnect_attempts: int = 0,
        retry_initial_delay: float = 1.0,
        retry_max_delay: float = 30.0,
        reconnect_on_clean_close: bool = False,
    ):
        self.market = market.strip().upper()
        self.timeframe = timeframe.strip().lower()
        if self.market not in {"NORMAL", "OTC"}:
            raise ValueError("Market must be NORMAL or OTC.")
        if self.timeframe not in MarketDataClient.TIMEFRAMES:
            raise ValueError(f"Unsupported timeframe: {self.timeframe}")
        if isinstance(max_reconnect_attempts, bool) or not isinstance(max_reconnect_attempts, int) or max_reconnect_attempts < 0:
            raise ValueError("max_reconnect_attempts must be a non-negative integer.")
        for name, value in (("retry_initial_delay", retry_initial_delay), ("retry_max_delay", retry_max_delay)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number.")
        if not isinstance(reconnect_on_clean_close, bool):
            raise ValueError("reconnect_on_clean_close must be a boolean.")

        self.max_reconnect_attempts = max_reconnect_attempts
        self.retry_initial_delay = float(retry_initial_delay)
        self.retry_max_delay = float(retry_max_delay)
        self.reconnect_on_clean_close = reconnect_on_clean_close
        self.stream = stream or LiveMarketStream()

        self.received_events = 0
        self.received_candles = 0
        self.completed_candles = 0
        self.rejected_candles = 0
        self.ignored_events = 0
        self.connection_attempts = 0
        self.reconnections = 0
        self.connection_failures = 0
        self.symbols = []
        self.running = False

    def process_event(self, event: dict[str, Any]) -> Optional[dict[str, Any]]:
        self.received_events += 1
        if not isinstance(event, dict):
            raise StreamCoordinatorError("Stream event must be a dictionary.")
        if event.get("event") != "candle":
            self.ignored_events += 1
            return None
        try:
            symbol = event.get("symbol")
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Candle has no valid symbol.")
            symbol = symbol.strip().upper()
            if event.get("market") != self.market:
                raise ValueError("Candle market does not match coordinator market.")
            if event.get("timeframe") != self.timeframe:
                raise ValueError("Candle timeframe does not match coordinator timeframe.")
            if event.get("complete") is not True:
                raise ValueError("Only provider-confirmed closed candles may be processed.")
            candle_values = MarketDataClient._validate_candle(event)
            period = MarketDataClient.TIMEFRAMES[self.timeframe]
            if candle_values["time"] % period != 0:
                raise ValueError("Candle timestamp is not aligned to its timeframe.")
            candle = {
                "symbol": symbol,
                "market": self.market,
                "timeframe": self.timeframe,
                **candle_values,
                "complete": True,
            }
        except Exception as exc:
            self.rejected_candles += 1
            logger.warning(
                "Rejected provider candle: %s (symbol=%r market=%r time=%r volume=%r)",
                exc, event.get("symbol"), event.get("market"),
                event.get("time"), event.get("volume"),
            )
            raise CandleRejectedError(str(exc)) from exc

        self.received_candles += 1
        self.completed_candles += 1
        return candle

    def _get_retry_delay(self, retry_number: int) -> float:
        return min(self.retry_initial_delay * (2 ** (retry_number - 1)), self.retry_max_delay)

    async def _wait_before_reconnect(self, retry_number: int) -> None:
        delay = self._get_retry_delay(retry_number)
        logger.warning(
            "Reconnecting to %s stream in %.2f seconds (retry %s/%s).",
            self.market, delay, retry_number, self.max_reconnect_attempts,
        )
        await asyncio.sleep(delay)

    async def run(
        self,
        symbols: list[str],
        params: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        if self.running:
            raise StreamCoordinatorError("Coordinator is already running.")
        if not isinstance(symbols, list) or not symbols:
            raise ValueError("At least one symbol is required.")
        normalized = []
        for symbol in symbols:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Every symbol must be a non-empty string.")
            value = symbol.strip().upper()
            if value not in normalized:
                normalized.append(value)
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be a dictionary.")
        stream_params = dict(params or {})
        stream_params["timeframe"] = self.timeframe
        self.symbols = normalized
        self.running = True
        retry_count = 0
        try:
            while True:
                self.connection_attempts += 1
                try:
                    async for event in self.stream.connect(
                        symbols=normalized, market=self.market, params=stream_params
                    ):
                        try:
                            candle = self.process_event(event)
                        except CandleRejectedError:
                            # Already counted and logged; keep the stream open.
                            continue
                        if candle is not None:
                            yield candle
                except asyncio.CancelledError:
                    raise
                except LiveStreamError:
                    self.connection_failures += 1
                    logger.exception("Live market stream failed.")
                    if retry_count >= self.max_reconnect_attempts:
                        raise
                    retry_count += 1
                    self.reconnections += 1
                    await self._wait_before_reconnect(retry_count)
                    continue
                except StreamCoordinatorError:
                    raise
                except Exception as exc:
                    logger.exception("Unexpected coordinator failure.")
                    raise StreamCoordinatorError("Unexpected stream coordination failure.") from exc

                if not self.reconnect_on_clean_close or retry_count >= self.max_reconnect_attempts:
                    break
                retry_count += 1
                self.reconnections += 1
                await self._wait_before_reconnect(retry_count)
        finally:
            self.running = False

    def get_status(self) -> dict[str, Any]:
        return {
            "provider": LiveMarketStream.PROVIDER,
            "market": self.market,
            "timeframe": self.timeframe,
            "running": self.running,
            "symbols": list(self.symbols),
            "received_events": self.received_events,
            "received_candles": self.received_candles,
            "completed_candles": self.completed_candles,
            "rejected_candles": self.rejected_candles,
            "ignored_events": self.ignored_events,
            "connection_attempts": self.connection_attempts,
            "reconnections": self.reconnections,
            "connection_failures": self.connection_failures,
            "max_reconnect_attempts": self.max_reconnect_attempts,
            "retry_initial_delay": self.retry_initial_delay,
            "retry_max_delay": self.retry_max_delay,
            "reconnect_on_clean_close": self.reconnect_on_clean_close,
        }

    def reset(self) -> None:
        if self.running:
            raise StreamCoordinatorError("Stop the coordinator before resetting it.")
        self.received_events = 0
        self.received_candles = 0
        self.completed_candles = 0
        self.rejected_candles = 0
        self.ignored_events = 0
        self.connection_attempts = 0
        self.reconnections = 0
        self.connection_failures = 0
        self.symbols = []

"""Coordinates live Pocket Option DEMO candle streams and their reconnection.

Pocket Option supplies live price ticks. It sends no candle-close event and
does not confirm any candle. SPECTRA builds candles from the ticks it
observes (see data.candle_builder), and data.live_stream passes on only those
it infers to be complete. The "complete" flag checked here records that
inference, not a confirmation from the provider.

The rules and limits of that inference are described in data.live_stream.
No synthetic ticks or prices are created.
"""
import asyncio
import logging
import math

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, Optional

from data.live_stream import (
    LiveMarketStream,
    LiveStreamConfigError,
    LiveStreamError,
)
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
        max_reconnect_attempts: Optional[int] = 0,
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
        # None means keep reconnecting; the delay is still capped.
        if max_reconnect_attempts is not None and (
            isinstance(max_reconnect_attempts, bool)
            or not isinstance(max_reconnect_attempts, int)
            or max_reconnect_attempts < 0
        ):
            raise ValueError("max_reconnect_attempts must be a non-negative integer or None.")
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
        self.state = "stopped"
        self.last_error = None
        self.last_error_at = None

    def health(self) -> str:
        """healthy, connecting, reconnecting, stopped or failed."""
        if not self.running:
            return "failed" if self.state == "failed" else "stopped"
        if self.state == "reconnecting":
            return "reconnecting"
        connected = getattr(self.stream, "last_status", None) == "connected"
        if connected and getattr(self.stream, "last_tick_at", None):
            return "healthy"
        return "connecting"

    def _record_error(self, message: str) -> None:
        self.last_error = message
        self.last_error_at = datetime.now(timezone.utc).isoformat()

    def _can_retry(self, retry_count: int) -> bool:
        return (
            self.max_reconnect_attempts is None
            or retry_count < self.max_reconnect_attempts
        )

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
                raise ValueError("Only candles marked complete may be processed.")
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
        # The exponent is bounded so unlimited retries cannot overflow a float.
        exponent = min(retry_number - 1, 30)
        return min(self.retry_initial_delay * (2 ** exponent), self.retry_max_delay)

    async def _wait_before_reconnect(self, retry_number: int) -> None:
        delay = self._get_retry_delay(retry_number)
        logger.warning(
            "Reconnecting to %s stream in %.2f seconds (retry %s/%s).",
            self.market, delay, retry_number,
            "unlimited" if self.max_reconnect_attempts is None else self.max_reconnect_attempts,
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
        self.state = "connecting"
        try:
            while True:
                self.connection_attempts += 1
                events = None
                try:
                    events = self.stream.connect(
                        symbols=normalized, market=self.market, params=stream_params
                    )
                    async for event in events:
                        try:
                            candle = self.process_event(event)
                        except CandleRejectedError:
                            # Already counted and logged; keep the stream open.
                            continue
                        if candle is not None:
                            # With unlimited retries, a working connection
                            # restarts the backoff. A fixed limit stays a total.
                            if self.max_reconnect_attempts is None:
                                retry_count = 0
                            yield candle
                except asyncio.CancelledError:
                    raise
                except LiveStreamConfigError as exc:
                    self.connection_failures += 1
                    self._record_error(str(exc))
                    self.state = "failed"
                    raise
                except LiveStreamError as exc:
                    self.connection_failures += 1
                    self._record_error(str(exc))
                    logger.exception("Live market stream failed.")
                    if not self._can_retry(retry_count):
                        self.state = "failed"
                        raise
                    retry_count += 1
                    self.reconnections += 1
                    self.state = "reconnecting"
                    await self._wait_before_reconnect(retry_count)
                    self.state = "connecting"
                    continue
                except StreamCoordinatorError as exc:
                    self._record_error(str(exc))
                    self.state = "failed"
                    raise
                except Exception as exc:
                    self._record_error(f"Unexpected failure ({type(exc).__name__}).")
                    self.state = "failed"
                    logger.exception("Unexpected coordinator failure.")
                    raise StreamCoordinatorError("Unexpected stream coordination failure.") from exc
                finally:
                    # Close the provider connection now, not at garbage collection.
                    close = getattr(events, "aclose", None)
                    if close is not None:
                        await close()

                if not self.reconnect_on_clean_close or not self._can_retry(retry_count):
                    break
                retry_count += 1
                self.reconnections += 1
                self.state = "reconnecting"
                await self._wait_before_reconnect(retry_count)
                self.state = "connecting"
        finally:
            self.running = False
            if self.state != "failed":
                self.state = "stopped"

    def get_status(self) -> dict[str, Any]:
        return {
            "provider": LiveMarketStream.PROVIDER,
            "market": self.market,
            "timeframe": self.timeframe,
            "running": self.running,
            "health": self.health(),
            "last_error": self.last_error,
            "last_error_at": self.last_error_at,
            "last_tick_at": getattr(self.stream, "last_tick_at", None),
            "rejected_ticks": getattr(self.stream, "rejected_ticks", 0),
            "partial_candles_discarded": getattr(self.stream, "partial_candles_discarded", 0),
            "last_disconnect_reason": getattr(self.stream, "last_disconnect_reason", None),
            "last_connection_duration_seconds": getattr(self.stream, "last_connection_duration_seconds", None),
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
        self.state = "stopped"
        self.last_error = None
        self.last_error_at = None

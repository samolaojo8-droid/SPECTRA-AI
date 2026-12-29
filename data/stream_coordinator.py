"""
SPECTRA-AI Stream Coordinator.

Connects:
    LiveMarketStream
        |
        v
    StreamCoordinator
        |
        v
    CandleBuilder
        |
        v
    Completed OHLC candles

Supports multiple symbols and separate NORMAL / OTC instances.

Includes configurable reconnection and exponential backoff.

This module does not place trades.
"""

import asyncio
import logging
import math

from collections.abc import AsyncIterator
from typing import Any, Optional

from data.live_stream import (
    LiveMarketStream,
    LiveStreamError,
)

from data.candle_builder import (
    CandleBuilder,
    CandleBuilderError,
)


logger = logging.getLogger("SPECTRA.STREAM_COORDINATOR")


class StreamCoordinatorError(Exception):
    """Raised when stream coordination fails."""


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
            raise ValueError(
                "Market must be NORMAL or OTC."
            )

        if self.timeframe not in CandleBuilder.TIMEFRAMES:
            raise ValueError(
                f"Unsupported timeframe: {self.timeframe}"
            )

        if (
            isinstance(max_reconnect_attempts, bool)
            or not isinstance(max_reconnect_attempts, int)
            or max_reconnect_attempts < 0
        ):
            raise ValueError(
                "max_reconnect_attempts must be a "
                "non-negative integer."
            )

        if (
            isinstance(retry_initial_delay, bool)
            or not isinstance(retry_initial_delay, (int, float))
            or not math.isfinite(retry_initial_delay)
            or retry_initial_delay < 0
        ):
            raise ValueError(
                "retry_initial_delay must be a finite "
                "non-negative number."
            )

        if (
            isinstance(retry_max_delay, bool)
            or not isinstance(retry_max_delay, (int, float))
            or not math.isfinite(retry_max_delay)
            or retry_max_delay < 0
        ):
            raise ValueError(
                "retry_max_delay must be a finite "
                "non-negative number."
            )

        if not isinstance(reconnect_on_clean_close, bool):
            raise ValueError(
                "reconnect_on_clean_close must be a boolean."
            )

        self.max_reconnect_attempts = max_reconnect_attempts
        self.retry_initial_delay = float(retry_initial_delay)
        self.retry_max_delay = float(retry_max_delay)
        self.reconnect_on_clean_close = reconnect_on_clean_close

        self.stream = stream or LiveMarketStream()

        self.builders: dict[str, CandleBuilder] = {}

        self.received_events = 0
        self.received_ticks = 0
        self.completed_candles = 0
        self.rejected_ticks = 0
        self.ignored_events = 0

        # Connection recovery counters.
        self.connection_attempts = 0
        self.reconnections = 0
        self.connection_failures = 0

        self.running = False

    def _get_builder(self, symbol: str) -> CandleBuilder:
        symbol = symbol.strip().upper()

        if symbol not in self.builders:
            self.builders[symbol] = CandleBuilder(
                symbol=symbol,
                market=self.market,
                timeframe=self.timeframe,
            )

        return self.builders[symbol]

    def process_event(
        self,
        event: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """
        Process one normalized stream event.

        Returns a completed candle or None.
        """

        self.received_events += 1

        if not isinstance(event, dict):
            raise StreamCoordinatorError(
                "Stream event must be a dictionary."
            )

        event_type = event.get("event")

        if event_type != "tick":
            self.ignored_events += 1
            return None

        symbol = event.get("symbol")

        if not isinstance(symbol, str) or not symbol.strip():
            self.rejected_ticks += 1

            raise StreamCoordinatorError(
                "Tick event has no valid symbol."
            )

        if event.get("market") != self.market:
            self.rejected_ticks += 1

            raise StreamCoordinatorError(
                "Tick market does not match coordinator market."
            )

        builder = self._get_builder(symbol)

        try:
            completed = builder.add_event(event)

        except CandleBuilderError:
            self.rejected_ticks += 1

            logger.warning(
                "Rejected tick for %s.",
                symbol,
                exc_info=True,
            )

            return None

        self.received_ticks += 1

        if completed is not None:
            self.completed_candles += 1

            logger.info(
                "Completed candle: %s %s %s",
                completed["symbol"],
                completed["market"],
                completed["timeframe"],
            )

        return completed

    def _get_retry_delay(self, retry_number: int) -> float:
        """
        Calculate exponential backoff.

        retry_number is one-based:
            Retry 1: initial delay
            Retry 2: initial delay * 2
            Retry 3: initial delay * 4

        The result never exceeds retry_max_delay.
        """

        delay = self.retry_initial_delay * (
            2 ** (retry_number - 1)
        )

        return min(
            delay,
            self.retry_max_delay,
        )

    async def _wait_before_reconnect(
        self,
        retry_number: int,
    ) -> None:

        delay = self._get_retry_delay(retry_number)

        logger.warning(
            "Reconnecting to %s stream in %.2f seconds "
            "(retry %s/%s).",
            self.market,
            delay,
            retry_number,
            self.max_reconnect_attempts,
        )

        await asyncio.sleep(delay)

    async def run(
        self,
        symbols: list[str],
        params: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Consume the configured live stream.

        Completed candles are yielded to the caller.

        Reconnection is disabled by default.

        When enabled, only LiveStreamError and optionally
        clean stream termination trigger reconnection.

        CandleBuilder instances are preserved across reconnects.
        """

        if self.running:
            raise StreamCoordinatorError(
                "Coordinator is already running."
            )

        if not isinstance(symbols, list) or not symbols:
            raise ValueError(
                "At least one symbol is required."
            )

        normalized_symbols = []

        for symbol in symbols:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError(
                    "Every symbol must be a non-empty string."
                )

            normalized = symbol.strip().upper()

            if normalized not in normalized_symbols:
                normalized_symbols.append(normalized)

        self.running = True

        retry_count = 0

        logger.info(
            "Starting %s stream for %s symbols.",
            self.market,
            len(normalized_symbols),
        )

        try:
            while True:

                self.connection_attempts += 1

                logger.info(
                    "Opening %s stream connection (attempt %s).",
                    self.market,
                    self.connection_attempts,
                )

                try:
                    async for event in self.stream.connect(
                        symbols=normalized_symbols,
                        market=self.market,
                        params=params,
                    ):
                        candle = self.process_event(event)

                        if candle is not None:
                            yield candle

                except LiveStreamError:
                    self.connection_failures += 1

                    logger.exception(
                        "Live market stream failed."
                    )

                    if (
                        retry_count
                        >= self.max_reconnect_attempts
                    ):
                        raise

                    retry_count += 1
                    self.reconnections += 1

                    await self._wait_before_reconnect(
                        retry_count
                    )

                    continue

                except StreamCoordinatorError:
                    logger.exception(
                        "Stream coordinator failed."
                    )
                    raise

                except Exception as exc:
                    logger.exception(
                        "Unexpected coordinator failure."
                    )

                    raise StreamCoordinatorError(
                        "Unexpected stream coordination failure."
                    ) from exc

                # The stream ended without raising an exception.
                if not self.reconnect_on_clean_close:
                    logger.info(
                        "Live stream ended normally."
                    )
                    break

                if (
                    retry_count
                    >= self.max_reconnect_attempts
                ):
                    logger.info(
                        "Clean stream termination reached "
                        "the reconnection limit."
                    )
                    break

                retry_count += 1
                self.reconnections += 1

                logger.warning(
                    "Live stream closed normally. "
                    "Attempting reconnection."
                )

                await self._wait_before_reconnect(
                    retry_count
                )

        finally:
            self.running = False

            logger.info(
                "Stream stopped. "
                "Completed candles: %s | "
                "Connection attempts: %s | "
                "Reconnections: %s | "
                "Connection failures: %s",
                self.completed_candles,
                self.connection_attempts,
                self.reconnections,
                self.connection_failures,
            )

    def get_builder(
        self,
        symbol: str,
    ) -> Optional[CandleBuilder]:

        if not isinstance(symbol, str):
            return None

        return self.builders.get(symbol.strip().upper())

    def get_all_completed_candles(
        self,
        limit_per_symbol: Optional[int] = None,
    ) -> dict[str, list[dict[str, Any]]]:

        return {
            symbol: builder.get_completed_candles(
                limit=limit_per_symbol
            )
            for symbol, builder in self.builders.items()
        }

    def get_status(self) -> dict[str, Any]:

        return {
            "market": self.market,
            "timeframe": self.timeframe,
            "running": self.running,
            "symbols": list(self.builders.keys()),
            "received_events": self.received_events,
            "received_ticks": self.received_ticks,
            "completed_candles": self.completed_candles,
            "rejected_ticks": self.rejected_ticks,
            "ignored_events": self.ignored_events,
            "connection_attempts": self.connection_attempts,
            "reconnections": self.reconnections,
            "connection_failures": self.connection_failures,
            "max_reconnect_attempts": self.max_reconnect_attempts,
            "retry_initial_delay": self.retry_initial_delay,
            "retry_max_delay": self.retry_max_delay,
            "reconnect_on_clean_close": self.reconnect_on_clean_close,
            "builders": {
                symbol: builder.get_status()
                for symbol, builder in self.builders.items()
            },
        }

    def reset(self) -> None:
        """Reset coordinator counters and candle builders."""

        if self.running:
            raise StreamCoordinatorError(
                "Stop the coordinator before resetting it."
            )

        self.builders.clear()

        self.received_events = 0
        self.received_ticks = 0
        self.completed_candles = 0
        self.rejected_ticks = 0
        self.ignored_events = 0

        self.connection_attempts = 0
        self.reconnections = 0
        self.connection_failures = 0
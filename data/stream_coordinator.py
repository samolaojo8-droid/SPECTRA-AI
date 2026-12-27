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

This module does not place trades.
"""

import logging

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

        self.stream = stream or LiveMarketStream()

        self.builders: dict[str, CandleBuilder] = {}

        self.received_events = 0
        self.received_ticks = 0
        self.completed_candles = 0
        self.rejected_ticks = 0
        self.ignored_events = 0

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

    async def run(
        self,
        symbols: list[str],
        params: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Start consuming the configured live stream.

        Yields completed candles.

        The stream URL and provider-specific parameters must be
        configured using a verified provider specification.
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

        logger.info(
            "Starting %s stream for %s symbols.",
            self.market,
            len(normalized_symbols),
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
            logger.exception(
                "Live market stream failed."
            )
            raise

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

        finally:
            self.running = False

            logger.info(
                "Stream stopped. Completed candles: %s",
                self.completed_candles,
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
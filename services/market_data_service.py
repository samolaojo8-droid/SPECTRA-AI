import asyncio
import logging

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from data.persistent_stream import (
    PersistentStream,
    PersistentStreamError,
)


logger = logging.getLogger("SPECTRA.MARKET_SERVICE")


class MarketDataServiceError(Exception):
    """Raised when the market data service fails."""


class MarketDataService:

    def __init__(
        self,
        persistent_stream: PersistentStream,
    ):
        if persistent_stream is None:
            raise MarketDataServiceError(
                "A persistent stream is required."
            )

        self.persistent_stream = persistent_stream

        self.task: Optional[asyncio.Task] = None

        self.running = False
        self.started_at = None
        self.stopped_at = None
        self.last_error = None
        self.last_candle = None

        self.candles_processed = 0

    async def start(self) -> Dict[str, Any]:

        if self.running:
            raise MarketDataServiceError(
                "Market data service is already running."
            )

        if self.task is not None and not self.task.done():
            raise MarketDataServiceError(
                "A market data service task is already active."
            )

        self.running = True
        self.last_error = None
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.stopped_at = None

        self.task = asyncio.create_task(
            self._run(),
            name="spectra-market-data-service",
        )

        logger.info(
            "Market data service started."
        )

        return self.get_status()

    async def _run(self) -> None:

        try:
            async for candle in self.persistent_stream.run():

                self.last_candle = {
                    "symbol": candle.get("symbol"),
                    "market": candle.get("market"),
                    "timeframe": candle.get("timeframe"),
                    "time": candle.get("time"),
                    "close": candle.get("close"),
                }

                self.candles_processed += 1

                logger.info(
                    "Market candle processed: %s %s %s",
                    candle.get("symbol"),
                    candle.get("market"),
                    candle.get("timeframe"),
                )

        except asyncio.CancelledError:
            logger.info(
                "Market data service cancellation requested."
            )
            raise

        except PersistentStreamError as exc:
            self.last_error = str(exc)

            logger.exception(
                "Persistent market stream failed."
            )

        except Exception as exc:
            self.last_error = str(exc)

            logger.exception(
                "Unexpected market data service failure."
            )

        finally:
            self.running = False
            self.stopped_at = datetime.now(
                timezone.utc
            ).isoformat()

            logger.info(
                "Market data service stopped."
            )

    async def stop(self) -> Dict[str, Any]:

        if self.task is not None and not self.task.done():

            self.task.cancel()

            try:
                await self.task

            except asyncio.CancelledError:
                logger.info(
                    "Market data service stopped safely."
                )

        self.running = False

        if self.stopped_at is None:
            self.stopped_at = datetime.now(
                timezone.utc
            ).isoformat()

        return self.get_status()

    async def wait(self) -> Dict[str, Any]:

        if self.task is not None:
            await self.task

        return self.get_status()

    def get_status(self) -> Dict[str, Any]:

        stream_status = self.persistent_stream.get_status()

        return {
            "service": "SPECTRA-MARKET-DATA",
            "running": self.running,
            "started_at": self.started_at,
            "stopped_at": self.stopped_at,
            "candles_processed": self.candles_processed,
            "last_candle": self.last_candle,
            "last_error": self.last_error,
            "stream": stream_status,
        }

    def close(self) -> None:

        if self.running:
            raise MarketDataServiceError(
                "Stop the service before closing its repository."
            )

        self.persistent_stream.close()

        logger.info(
            "Market data service resources closed."
        )
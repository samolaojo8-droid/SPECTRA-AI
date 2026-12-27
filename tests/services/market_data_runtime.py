import logging

from typing import Any, Dict, Optional

from data.stream_coordinator import StreamCoordinator
from data.persistent_stream import PersistentStream
from database.candle_repository import CandleRepository
from services.market_data_service import MarketDataService


logger = logging.getLogger("SPECTRA.MARKET_RUNTIME")


class MarketDataRuntimeError(Exception):
    """Raised when market-data runtime operations fail."""


class MarketDataRuntime:

    def __init__(
        self,
        coordinator: StreamCoordinator,
        repository: Optional[CandleRepository] = None,
    ):
        if coordinator is None:
            raise MarketDataRuntimeError(
                "A stream coordinator is required."
            )

        self.repository = repository or CandleRepository()

        self.persistent_stream = PersistentStream(
            coordinator=coordinator,
            repository=self.repository,
        )

        self.service = MarketDataService(
            persistent_stream=self.persistent_stream
        )

        self.closed = False

    async def start(self) -> Dict[str, Any]:

        if self.closed:
            raise MarketDataRuntimeError(
                "Runtime has already been closed."
            )

        try:
            return await self.service.start()

        except Exception as exc:
            logger.exception(
                "Could not start market-data runtime."
            )

            raise MarketDataRuntimeError(
                "Market-data runtime failed to start."
            ) from exc

    async def stop(self) -> Dict[str, Any]:

        if self.closed:
            return self.get_status()

        try:
            return await self.service.stop()

        except Exception as exc:
            logger.exception(
                "Could not stop market-data runtime."
            )

            raise MarketDataRuntimeError(
                "Market-data runtime failed to stop."
            ) from exc

    async def wait(self) -> Dict[str, Any]:

        return await self.service.wait()

    def get_status(self) -> Dict[str, Any]:

        return {
            "runtime": "SPECTRA-MARKET-RUNTIME",
            "closed": self.closed,
            "service": self.service.get_status(),
        }

    def close(self) -> None:

        if self.closed:
            return

        if self.service.running:
            raise MarketDataRuntimeError(
                "Stop the runtime before closing it."
            )

        self.service.close()
        self.closed = True

        logger.info(
            "Market-data runtime resources released."
        )
import asyncio
import logging

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from data.live_stream import LiveStreamConfigError
from data.persistent_stream import (
    PersistentStream,
    PersistentStreamError,
)


logger = logging.getLogger("SPECTRA.MARKET_SERVICE")


# ============================================================
# EXCEPTIONS
# ============================================================

class MarketDataServiceError(Exception):
    """Raised when the market data service fails."""


# ============================================================
# MARKET DATA SERVICE
# ============================================================

class MarketDataService:

    def __init__(
        self,
        persistent_stream: Optional[PersistentStream] = None,
        persistent_streams: Optional[list] = None,
        restart_failed_streams: bool = False,
        restart_initial_delay: float = 1.0,
        restart_max_delay: float = 60.0,
    ):

        self.restart_failed_streams = restart_failed_streams
        self.restart_initial_delay = restart_initial_delay
        self.restart_max_delay = restart_max_delay
        self._stopping = False
        # Keyed by stream index: "restarting" or "failed".
        self._stream_states = {}
        self.stream_restarts = 0

        streams = []

        if persistent_stream is not None:
            streams.append(persistent_stream)

        if persistent_streams is not None:

            if not isinstance(persistent_streams, (list, tuple)):

                raise MarketDataServiceError(
                    "persistent_streams must be a list or tuple."
                )

            streams.extend(persistent_streams)

        if not streams:

            raise MarketDataServiceError(
                "At least one persistent stream is required."
            )

        if any(stream is None for stream in streams):

            raise MarketDataServiceError(
                "Persistent streams cannot contain None."
            )

        self.persistent_streams = list(streams)

        # Backward compatibility.
        self.persistent_stream = self.persistent_streams[0]

        self.task: Optional[asyncio.Task] = None

        self.running = False

        self.started_at = None
        self.stopped_at = None

        self.last_error = None
        self.last_candle = None

        self.candles_processed = 0

        self.stream_errors = {}

    # ========================================================
    # START
    # ========================================================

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

        self.started_at = datetime.now(
            timezone.utc
        ).isoformat()

        self.stopped_at = None

        self.last_error = None
        self.last_candle = None

        self.candles_processed = 0
        self.stream_errors = {}
        self._stopping = False
        self._stream_states = {}
        self.stream_restarts = 0

        self.task = asyncio.create_task(
            self._run(),
            name="spectra-market-data-service",
        )

        logger.info(
            "Market data service started with %s streams.",
            len(self.persistent_streams),
        )

        return self.get_status()

    # ========================================================
    # STREAM CONSUMER
    # ========================================================

    async def _consume_stream(
        self,
        stream: PersistentStream,
    ) -> None:

        # The coordinator attribute is optional.
        # This also supports compatible test doubles.

        coordinator = getattr(
            stream,
            "coordinator",
            None,
        )

        market = getattr(
            coordinator,
            "market",
            None,
        )

        if market is None:

            try:

                market = stream.get_status().get(
                    "market",
                    "UNKNOWN",
                )

            except Exception:

                market = "UNKNOWN"

        index = self.persistent_streams.index(stream)
        failures = 0

        while True:

            self._stream_states.pop(index, None)

            try:

                async for candle in stream.run():

                    failures = 0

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

                error = None

            except asyncio.CancelledError:

                logger.info(
                    "%s market stream cancellation requested.",
                    market,
                )

                raise

            except PersistentStreamError as exc:

                error = exc

                self.stream_errors[market] = str(exc)

                self.last_error = str(exc)

                logger.exception(
                    "%s persistent market stream failed.",
                    market,
                )

            except Exception as exc:

                error = exc

                self.stream_errors[market] = str(exc)

                self.last_error = str(exc)

                logger.exception(
                    "Unexpected %s market stream failure.",
                    market,
                )

            if self._stopping or not self.restart_failed_streams:
                return

            if isinstance(getattr(error, "__cause__", None), LiveStreamConfigError):

                self._stream_states[index] = "failed"

                logger.error(
                    "%s market stream will not restart: fix its configuration.",
                    market,
                )

                return

            failures += 1
            self.stream_restarts += 1
            self._stream_states[index] = "restarting"

            delay = min(
                self.restart_initial_delay * (2 ** min(failures - 1, 30)),
                self.restart_max_delay,
            )

            logger.warning(
                "Restarting %s market stream in %.2f seconds.",
                market,
                delay,
            )

            await asyncio.sleep(delay)

    # ========================================================
    # MAIN SERVICE TASK
    # ========================================================

    async def _run(self) -> None:

        try:

            await asyncio.gather(
                *[
                    self._consume_stream(stream)
                    for stream in self.persistent_streams
                ]
            )

        except asyncio.CancelledError:

            logger.info(
                "Market data service cancellation requested."
            )

            raise

        except Exception as exc:

            self.last_error = str(exc)

            logger.exception(
                "Market data service encountered an unexpected failure."
            )

        finally:

            self.running = False

            self.stopped_at = datetime.now(
                timezone.utc
            ).isoformat()

            logger.info(
                "Market data service stopped. "
                "Candles processed: %s",
                self.candles_processed,
            )

    # ========================================================
    # STOP
    # ========================================================

    async def stop(self) -> Dict[str, Any]:

        self._stopping = True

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

    # ========================================================
    # WAIT
    # ========================================================

    async def wait(self) -> Dict[str, Any]:

        if self.task is not None:

            await self.task

        return self.get_status()

    # ========================================================
    # STATUS
    # ========================================================

    def get_status(self) -> Dict[str, Any]:

        stream_statuses = []

        for index, stream in enumerate(self.persistent_streams):

            status = dict(stream.get_status())

            # Persistence failures are only known here, not to the stream.
            error = self.stream_errors.get(status.get("market"))

            if error and not status.get("last_error"):
                status["last_error"] = error

            if self.running and index in self._stream_states:
                status["health"] = self._stream_states[index]

            elif not self.running:
                if status.get("health") != "failed":
                    status["health"] = "stopped"

            stream_statuses.append(status)

        return {
            "service": "SPECTRA-MARKET-DATA",
            "running": self.running,
            "healthy": self.running and all(
                status.get("health") == "healthy"
                for status in stream_statuses
            ),
            "stream_restarts": self.stream_restarts,
            "started_at": self.started_at,
            "stopped_at": self.stopped_at,
            "candles_processed": self.candles_processed,
            "last_candle": self.last_candle,
            "last_error": self.last_error,
            "stream_errors": dict(self.stream_errors),

            # Original single-stream interface.
            "stream": stream_statuses[0],

            # Multi-stream interface.
            "streams": stream_statuses,
        }

    # ========================================================
    # RESOURCE CLEANUP
    # ========================================================

    def close(self) -> None:

        if self.running:

            raise MarketDataServiceError(
                "Stop the service before closing its repositories."
            )

        closed_repositories = set()

        for stream in self.persistent_streams:

            repository = getattr(
                stream,
                "repository",
                None,
            )

            if repository is not None:

                repository_id = id(repository)

                if repository_id in closed_repositories:
                    continue

                closed_repositories.add(repository_id)

            stream.close()

        logger.info(
            "Market data service resources closed."
        )
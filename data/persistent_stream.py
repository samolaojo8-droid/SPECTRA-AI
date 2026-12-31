import logging
import os

from typing import Any, AsyncIterator, Dict, Optional

from data.stream_coordinator import StreamCoordinator
from database.candle_repository import (
    CandleRepository,
    InvalidCandleError,
)


logger = logging.getLogger("SPECTRA.PERSISTENT_STREAM")


class PersistentStreamError(Exception):
    """Raised when candle streaming or persistence fails."""


class PersistentStream:

    def __init__(
        self,
        coordinator: StreamCoordinator,
        repository: Optional[CandleRepository] = None,
        symbols: Optional[list[str]] = None,
        stream_params: Optional[dict[str, Any]] = None,
    ):
        if coordinator is None:
            raise PersistentStreamError(
                "A stream coordinator is required."
            )

        self.coordinator = coordinator

        self.repository = (
            repository
            if repository is not None
            else CandleRepository()
        )

        configured_symbols = symbols

        if configured_symbols is None:
            environment_symbols = os.getenv(
                "SPECTRA_SYMBOLS",
                "",
            )

            if environment_symbols.strip():
                configured_symbols = [
                    symbol.strip()
                    for symbol in environment_symbols.split(",")
                    if symbol.strip()
                ]

        if configured_symbols is not None:

            if (
                not isinstance(
                    configured_symbols,
                    (list, tuple, set),
                )
                or not configured_symbols
            ):
                raise ValueError(
                    "symbols must be a non-empty collection."
                )

            normalized_symbols = []

            for symbol in configured_symbols:

                if (
                    not isinstance(symbol, str)
                    or not symbol.strip()
                ):
                    raise ValueError(
                        "Every configured symbol must be "
                        "a non-empty string."
                    )

                normalized = symbol.strip().upper()

                if normalized not in normalized_symbols:
                    normalized_symbols.append(normalized)

            self.symbols = normalized_symbols

        else:
            self.symbols = None

        if (
            stream_params is not None
            and not isinstance(stream_params, dict)
        ):
            raise ValueError(
                "stream_params must be a dictionary."
            )

        self.stream_params = (
            dict(stream_params)
            if stream_params is not None
            else None
        )

        self.running = False

        self.candles_received = 0
        self.candles_saved = 0
        self.duplicates = 0
        self.persistence_errors = 0
        self.candles_rejected = 0

    def _prepare_candle(
        self,
        candle: Dict[str, Any],
    ) -> Dict[str, Any]:

        if not isinstance(candle, dict):
            raise PersistentStreamError(
                "Stream returned an invalid candle."
            )

        prepared = dict(candle)

        prepared.setdefault(
            "market",
            self.coordinator.market,
        )

        prepared.setdefault(
            "timeframe",
            self.coordinator.timeframe,
        )

        required_fields = {
            "symbol",
            "market",
            "timeframe",
            "time",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "complete",
        }

        missing = required_fields.difference(prepared)

        if missing:
            raise PersistentStreamError(
                f"Candle is missing fields: {sorted(missing)}"
            )

        return prepared

    async def run(self) -> AsyncIterator[Dict[str, Any]]:

        if self.running:
            raise PersistentStreamError(
                "Persistent stream is already running."
            )

        self.running = True
        coordinator_stream = None

        logger.info(
            "Starting persistent candle stream. "
            "Market=%s Symbols=%s",
            getattr(self.coordinator, "market", "UNKNOWN"),
            self.symbols or [],
        )

        try:

            if self.symbols is not None:

                coordinator_stream = self.coordinator.run(
                    symbols=self.symbols,
                    params=self.stream_params,
                )

            elif isinstance(self.coordinator, StreamCoordinator):

                raise PersistentStreamError(
                    "At least one symbol must be configured "
                    "for a live persistent stream."
                )

            else:
                # Preserve compatibility with existing test mocks.
                coordinator_stream = self.coordinator.run()

            async for candle in coordinator_stream:

                self.candles_received += 1

                prepared = self._prepare_candle(candle)

                try:

                    result = self.repository.save_candle(
                        prepared
                    )

                except InvalidCandleError as exc:

                    # Bad data affects only this candle. Database
                    # failures below still stop the stream.
                    self.candles_rejected += 1

                    logger.error(
                        "Skipped invalid candle: %s "
                        "(symbol=%r market=%r time=%r volume=%r)",
                        exc,
                        prepared["symbol"],
                        prepared["market"],
                        prepared["time"],
                        prepared["volume"],
                    )

                    continue

                except Exception as exc:

                    self.persistence_errors += 1

                    logger.exception(
                        "Failed to persist candle."
                    )

                    raise PersistentStreamError(
                        "Candle persistence failed."
                    ) from exc

                status = (
                    result.get("status")
                    if isinstance(result, dict)
                    else None
                )

                if status == "SUCCESS":

                    self.candles_saved += 1

                elif status == "DUPLICATE":

                    self.duplicates += 1

                else:

                    self.persistence_errors += 1

                    raise PersistentStreamError(
                        f"Unexpected repository status: {status}"
                    )

                logger.debug(
                    "Candle processed: %s %s %s",
                    prepared["symbol"],
                    prepared["market"],
                    prepared["timeframe"],
                )

                yield prepared

        except PersistentStreamError:
            raise

        except Exception as exc:

            logger.exception(
                "Persistent stream stopped unexpectedly."
            )

            raise PersistentStreamError(
                "Persistent stream encountered an unexpected error."
            ) from exc

        finally:

            # Release the coordinator so the stream can be restarted.
            close = getattr(coordinator_stream, "aclose", None)

            try:
                if close is not None:
                    await close()
            finally:
                self.running = False

            logger.info(
                "Persistent stream stopped. "
                "Received=%s Saved=%s Duplicates=%s Errors=%s",
                self.candles_received,
                self.candles_saved,
                self.duplicates,
                self.persistence_errors,
            )

    def health(self) -> str:

        check = getattr(self.coordinator, "health", None)

        if check is not None and (self.running or check() == "failed"):
            return check()

        return "unknown" if self.running else "stopped"

    def get_status(self) -> Dict[str, Any]:

        return {
            "running": self.running,
            "health": self.health(),
            "last_error": getattr(self.coordinator, "last_error", None),
            "last_error_at": getattr(self.coordinator, "last_error_at", None),
            "candles_received": self.candles_received,
            "candles_saved": self.candles_saved,
            "duplicates": self.duplicates,
            "persistence_errors": self.persistence_errors,
            "candles_rejected": self.candles_rejected,
            "market": getattr(
                self.coordinator,
                "market",
                "UNKNOWN",
            ),
            "timeframe": getattr(
                self.coordinator,
                "timeframe",
                "UNKNOWN",
            ),
            "symbols": self.symbols or [],
        }

    def close(self) -> None:

        self.repository.close()

        logger.info(
            "Persistent stream repository closed."
        )
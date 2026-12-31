"""
SPECTRA-AI Candle Builder

Builds OHLC candles from observed live market ticks.

The provider sends no candle-close event. The builder finalizes a candle, and
sets "complete", when a tick for a later interval arrives (or close_current()
is called). That flag does not show the whole interval was observed: the live
stream applies that check before emitting a candle (see data.live_stream).

Features:
- Supports NORMAL and OTC markets.
- Supports multiple timeframes.
- Uses Unix timestamps without timezone offsets.
- Rejects invalid and out-of-order ticks.
- Detects missing candle intervals.
- Does not fabricate candles for missing data.
- Does not place trades.

Volume:
The live Pocket Option feed sends only asset, timestamp and price.
A live candle's ``volume`` is the number of price updates received in
its interval (a tick count). It is not traded market volume.
"""

import math
import logging

from typing import Any, Optional


logger = logging.getLogger("SPECTRA.CANDLE_BUILDER")


class CandleBuilderError(Exception):
    """Raised when candle construction fails."""


class CandleBuilder:

    TIMEFRAMES = {
        "5s": 5,
        "15s": 15,
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
    }

    VALID_MARKETS = {"NORMAL", "OTC"}

    def __init__(
        self,
        symbol: str,
        market: str = "NORMAL",
        timeframe: str = "1m",
    ):
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("A valid symbol is required.")

        if not isinstance(market, str):
            raise ValueError("Market must be a string.")

        if not isinstance(timeframe, str):
            raise ValueError("Timeframe must be a string.")

        self.symbol = symbol.strip().upper()
        self.market = market.strip().upper()
        self.timeframe = timeframe.strip().lower()

        if self.market not in self.VALID_MARKETS:
            raise ValueError("Market must be NORMAL or OTC.")

        if self.timeframe not in self.TIMEFRAMES:
            raise ValueError(
                f"Unsupported timeframe: {self.timeframe}"
            )

        self.interval = self.TIMEFRAMES[self.timeframe]

        self.current_candle: Optional[dict[str, Any]] = None

        self.last_tick_time: Optional[float] = None
        self.last_tick_price: Optional[float] = None

        self.missing_intervals: list[int] = []
        self.completed_candles: list[dict[str, Any]] = []

        self.total_ticks = 0
        self.rejected_ticks = 0

    @staticmethod
    def _validate_price(value: Any) -> float:
        if isinstance(value, bool):
            raise CandleBuilderError("Invalid tick price.")

        try:
            price = float(value)
        except (TypeError, ValueError):
            raise CandleBuilderError(
                "Tick price must be numeric."
            )

        if not math.isfinite(price) or price <= 0:
            raise CandleBuilderError(
                "Tick price must be positive and finite."
            )

        return price

    @staticmethod
    def _validate_timestamp(value: Any) -> float:
        if isinstance(value, bool):
            raise CandleBuilderError("Invalid tick timestamp.")

        try:
            timestamp = float(value)
        except (TypeError, ValueError):
            raise CandleBuilderError(
                "Tick timestamp must be numeric."
            )

        if not math.isfinite(timestamp) or timestamp <= 0:
            raise CandleBuilderError(
                "Tick timestamp must be positive and finite."
            )

        return timestamp

    def _validate_tick(
        self,
        tick: dict[str, Any],
    ) -> tuple[float, float]:

        if not isinstance(tick, dict):
            raise CandleBuilderError(
                "Tick must be a dictionary."
            )

        symbol = tick.get("symbol")
        market = tick.get("market")

        if not isinstance(symbol, str):
            raise CandleBuilderError(
                "Tick symbol is missing or invalid."
            )

        if symbol.strip().upper() != self.symbol:
            raise CandleBuilderError(
                "Tick symbol does not match this builder."
            )

        if not isinstance(market, str):
            raise CandleBuilderError(
                "Tick market is missing or invalid."
            )

        if market.strip().upper() != self.market:
            raise CandleBuilderError(
                "Tick market does not match this builder."
            )

        price = self._validate_price(tick.get("price"))
        timestamp = self._validate_timestamp(tick.get("time"))

        return timestamp, price

    def _candle_start(self, timestamp: float) -> int:
        return int(timestamp // self.interval) * self.interval

    def _create_candle(
        self,
        timestamp: float,
        price: float,
    ) -> dict[str, Any]:

        start = self._candle_start(timestamp)

        return {
            "symbol": self.symbol,
            "market": self.market,
            "timeframe": self.timeframe,
            "time": start,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": 1,
            "complete": False,
        }

    def _update_candle(self, price: float) -> None:
        candle = self.current_candle

        if candle is None:
            raise CandleBuilderError(
                "No active candle to update."
            )

        candle["high"] = max(candle["high"], price)
        candle["low"] = min(candle["low"], price)
        candle["close"] = price
        candle["volume"] += 1

    def _finalize_current(self) -> Optional[dict[str, Any]]:
        if self.current_candle is None:
            return None

        candle = dict(self.current_candle)
        candle["complete"] = True

        self.completed_candles.append(candle)

        # Prevent unbounded memory growth.
        if len(self.completed_candles) > 5000:
            self.completed_candles = (
                self.completed_candles[-5000:]
            )

        self.current_candle = None

        return candle

    def add_tick(
        self,
        tick: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """
        Process one tick.

        Returns:
            Finalized candle when a tick for a later interval arrives.
            None when the tick updates an unfinished candle.

        Missing intervals are recorded but never fabricated.
        """

        try:
            timestamp, price = self._validate_tick(tick)

            if (
                self.last_tick_time is not None
                and timestamp < self.last_tick_time
            ):
                raise CandleBuilderError(
                    "Out-of-order tick rejected."
                )

            if (
                self.last_tick_time is not None
                and timestamp == self.last_tick_time
            ):
                # Multiple prices can legitimately share a timestamp.
                # Their arrival order determines the candle close.
                pass

            tick_candle_start = self._candle_start(timestamp)

            completed = None

            if self.current_candle is None:
                self.current_candle = self._create_candle(
                    timestamp,
                    price,
                )

            else:
                current_start = self.current_candle["time"]

                if tick_candle_start == current_start:
                    self._update_candle(price)

                elif tick_candle_start > current_start:
                    completed = self._finalize_current()

                    next_expected = (
                        current_start + self.interval
                    )

                    while next_expected < tick_candle_start:
                        self.missing_intervals.append(
                            next_expected
                        )
                        next_expected += self.interval

                    self.current_candle = self._create_candle(
                        timestamp,
                        price,
                    )

                else:
                    raise CandleBuilderError(
                        "Tick belongs to an earlier candle."
                    )

            self.last_tick_time = timestamp
            self.last_tick_price = price
            self.total_ticks += 1

            return completed

        except CandleBuilderError:
            self.rejected_ticks += 1
            raise

    def add_event(
        self,
        event: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        """
        Accept a normalized event from LiveMarketStream.

        Non-tick events are ignored.
        """

        if not isinstance(event, dict):
            raise CandleBuilderError(
                "Stream event must be a dictionary."
            )

        if event.get("event") != "tick":
            return None

        return self.add_tick(event)

    def close_current(self) -> Optional[dict[str, Any]]:
        """
        Manually finalize the active candle.

        Use this only when the caller knows that the interval
        has ended or the stream is intentionally shutting down.
        """

        return self._finalize_current()

    def get_completed_candles(
        self,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:

        if limit is None:
            return [
                dict(candle)
                for candle in self.completed_candles
            ]

        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("Limit must be an integer.")

        if limit <= 0:
            raise ValueError("Limit must be positive.")

        return [
            dict(candle)
            for candle in self.completed_candles[-limit:]
        ]

    def get_missing_intervals(self) -> list[int]:
        return list(self.missing_intervals)

    def get_status(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "market": self.market,
            "timeframe": self.timeframe,
            "interval_seconds": self.interval,
            "total_ticks": self.total_ticks,
            "rejected_ticks": self.rejected_ticks,
            "completed_candles": len(
                self.completed_candles
            ),
            "missing_intervals": len(
                self.missing_intervals
            ),
            "has_active_candle": (
                self.current_candle is not None
            ),
            "last_tick_time": self.last_tick_time,
            "last_tick_price": self.last_tick_price,
        }

    def reset(self) -> None:
        """Clear candle state and accumulated history."""

        self.current_candle = None
        self.last_tick_time = None
        self.last_tick_price = None

        self.missing_intervals.clear()
        self.completed_candles.clear()

        self.total_ticks = 0
        self.rejected_ticks = 0
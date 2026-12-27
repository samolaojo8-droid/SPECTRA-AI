import logging
from collections import defaultdict
from datetime import datetime, timezone

logger = logging.getLogger("SPECTRA.CANDLES")


class CandleBuilder:

    TIMEFRAMES = {
        "5s": 5,
        "15s": 15,
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
        "15m": 900,
    }

    # Pocket Option OTC timestamps require
    # normalization according to the provider's
    # documented UTC+2 clock convention.

    OFFSETS = {
        "OTC": 7200,
        "NORMAL": 0,
    }

    def __init__(self, timeframes=None):

        self.timeframes = timeframes or [
            "15s",
            "30s",
            "1m",
            "3m",
            "5m",
        ]

        for tf in self.timeframes:
            if tf not in self.TIMEFRAMES:
                raise ValueError(
                    f"Unsupported timeframe: {tf}"
                )

        self.active = {}
        self.completed = defaultdict(list)
        self.last_timestamp = {}

    def add_tick(self, tick):

        symbol = tick.get("symbol")
        market = tick.get("market", "OTC").upper()

        if not symbol:
            return []

        if market not in self.OFFSETS:
            return []

        try:
            price = float(tick["price"])
            timestamp = int(tick["timestamp"])
        except (KeyError, TypeError, ValueError):
            return []

        if price <= 0 or timestamp <= 0:
            return []

        normalized_time = (
            timestamp - self.OFFSETS[market]
        )

        completed = []

        for timeframe in self.timeframes:

            seconds = self.TIMEFRAMES[timeframe]

            bucket = (
                normalized_time // seconds
            ) * seconds

            key = (
                market,
                symbol,
                timeframe,
            )

            previous_timestamp = self.last_timestamp.get(key)

            if (
                previous_timestamp is not None
                and normalized_time < previous_timestamp
            ):
                logger.warning(
                    "Out-of-order tick rejected: %s",
                    symbol,
                )
                continue

            current = self.active.get(key)

            if current is None:

                self.active[key] = {
                    "market": market,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "time": bucket,
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "tick_count": 1,
                }

            elif bucket == current["time"]:

                current["high"] = max(
                    current["high"], price
                )

                current["low"] = min(
                    current["low"], price
                )

                current["close"] = price

                current["tick_count"] += 1

            elif bucket > current["time"]:

                candle = self._finalize(current)

                completed.append(candle)

                self.active[key] = {
                    "market": market,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "time": bucket,
                    "open": price,
                    "high": price,
                    "low": price,
                    "close": price,
                    "tick_count": 1,
                }

            else:

                logger.warning(
                    "Late tick rejected: %s",
                    symbol,
                )

            self.last_timestamp[key] = max(
                normalized_time,
                previous_timestamp or normalized_time,
            )

        return completed

    @staticmethod
    def _finalize(candle):

        result = dict(candle)

        result["time_utc"] = datetime.fromtimestamp(
            result["time"],
            tz=timezone.utc,
        ).isoformat()

        result["closed"] = True

        return result

    def get_active_candle(
        self,
        market,
        symbol,
        timeframe,
    ):

        key = (
            market.upper(),
            symbol,
            timeframe,
        )

        candle = self.active.get(key)

        return dict(candle) if candle else None

    def get_completed_candles(
        self,
        market,
        symbol,
        timeframe,
    ):

        key = (
            market.upper(),
            symbol,
            timeframe,
        )

        return list(self.completed[key])

    def clear_completed(
        self,
        market,
        symbol,
        timeframe,
    ):

        key = (
            market.upper(),
            symbol,
            timeframe,
        )

        self.completed[key].clear()

    def get_status(self):

        return {
            "active_candles": len(self.active),
            "tracked_instruments": len({
                (key[0], key[1])
                for key in self.active
            }),
            "timeframes": self.timeframes,
        }
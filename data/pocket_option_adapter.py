"""Normalize Pocket Option demo feed items for SPECTRA-AI.

This module deliberately contains no order, deal, or execution operations.
It is SDK-independent so the normalization contract can be tested on the
project's existing Python 3.12 test runtime.
"""

import math


class PocketOptionDataError(ValueError):
    """Raised when a Pocket Option market-data item is invalid."""


class PocketOptionTickNormalizer:
    """Convert verified Pocket Option price updates to SPECTRA tick events."""

    SUPPORTED_ASSETS = {
        "EURUSD_otc",
    }

    def __init__(self, asset, market="OTC"):
        if not isinstance(asset, str) or not asset.strip():
            raise ValueError("asset must be a non-empty string")

        normalized_asset = asset.strip()

        if normalized_asset not in self.SUPPORTED_ASSETS:
            raise ValueError(
                f"Unverified Pocket Option asset: {normalized_asset}"
            )

        if not isinstance(market, str) or market.strip().upper() != "OTC":
            raise ValueError(
                "Only the verified OTC demo feed is currently supported"
            )

        self.asset = normalized_asset
        self.market = "OTC"

    @staticmethod
    def _positive_number(value, field):
        if isinstance(value, bool):
            raise PocketOptionDataError(f"Invalid {field}")

        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise PocketOptionDataError(f"Invalid {field}") from exc

        if not math.isfinite(number) or number <= 0:
            raise PocketOptionDataError(f"Invalid {field}")

        return number

    @classmethod
    def _timestamp_seconds(cls, value):
        timestamp = cls._positive_number(value, "timestamp")

        # The verified SDK feed supplies Unix timestamps in seconds.
        # Reject millisecond-like values rather than silently mis-bucketing.
        if timestamp >= 100_000_000_000:
            raise PocketOptionDataError(
                "Timestamp must be Unix seconds, not milliseconds"
            )

        return int(timestamp)

    def normalize_item(self, item):
        """Return one SPECTRA tick event or None for another asset."""
        item_asset = getattr(item, "asset", None)

        if item_asset is None:
            raise PocketOptionDataError("Market update is missing asset")

        if item_asset != self.asset and str(item_asset) != self.asset:
            return None

        price = self._positive_number(
            getattr(item, "value", None),
            "price",
        )
        timestamp = self._timestamp_seconds(
            getattr(item, "timestamp", None)
        )

        return {
            "event": "tick",
            "market": self.market,
            "symbol": self.asset.upper(),
            "price": price,
            "time": timestamp,
        }

    def normalize_items(self, items):
        if items is None:
            raise PocketOptionDataError("Market update collection is missing")

        try:
            iterator = iter(items)
        except TypeError as exc:
            raise PocketOptionDataError(
                "Market updates must be iterable"
            ) from exc

        events = []

        for item in iterator:
            event = self.normalize_item(item)

            if event is not None:
                events.append(event)

        return events

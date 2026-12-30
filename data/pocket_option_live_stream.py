"""Read-only Pocket Option demo stream adapter.

The adapter exposes the same async-generator contract as LiveMarketStream,
so StreamCoordinator can consume it without modification. It intentionally
has no order/deal/execution methods.
"""

import asyncio
import logging
import os

from data.pocket_option_adapter import (
    PocketOptionDataError,
    PocketOptionTickNormalizer,
)


logger = logging.getLogger("SPECTRA.POCKET_OPTION")


class PocketOptionStreamError(Exception):
    """Raised when the Pocket Option demo stream cannot run safely."""


class PocketOptionLiveStream:
    """Pocket Option DEMO price feed adapted to SPECTRA tick events."""

    ASSET_MAP = {
        "EURUSD_OTC": "EURUSD_otc",
    }

    def __init__(
        self,
        session=None,
        uid=None,
        is_demo=None,
        connect_timeout=40,
        client_factory=None,
        sdk_components=None,
    ):
        self.session = (
            session if session is not None
            else os.getenv("PO_SESSION", "")
        ).strip()

        self.uid = (
            uid if uid is not None
            else os.getenv("PO_UID", "")
        ).strip()

        self.is_demo = (
            is_demo if is_demo is not None
            else os.getenv("PO_IS_DEMO", "")
        ).strip()

        if not isinstance(connect_timeout, (int, float)) or isinstance(
            connect_timeout, bool
        ) or connect_timeout <= 0:
            raise ValueError("connect_timeout must be positive")

        self.connect_timeout = float(connect_timeout)
        self.client_factory = client_factory
        self.sdk_components = sdk_components

    def _load_sdk(self):
        if self.sdk_components is not None:
            return self.sdk_components

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.contrib.default_init import default_init
            from pocket_option.models import Asset, AuthorizationData
        except ImportError as exc:
            raise PocketOptionStreamError(
                "Pocket Option SDK is unavailable. Install "
                "pocket-option==0.4.0 in a Python 3.13+ environment."
            ) from exc

        return {
            "client_factory": self.client_factory or PocketOptionClient,
            "region": Regions.DEMO,
            "asset": Asset.EURUSD_otc,
            "authorization": AuthorizationData,
            "default_init": default_init,
        }

    @staticmethod
    def _normalize_market(market):
        if not isinstance(market, str) or market.strip().upper() != "OTC":
            raise PocketOptionStreamError(
                "Only the verified Pocket Option OTC demo feed is enabled."
            )
        return "OTC"

    @staticmethod
    def _normalize_symbols(symbols):
        if not isinstance(symbols, (list, tuple, set)) or not symbols:
            raise ValueError("symbols must be a non-empty collection")

        normalized = []
        for symbol in symbols:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("Every symbol must be a non-empty string")
            value = symbol.strip().upper()
            if value not in PocketOptionLiveStream.ASSET_MAP:
                raise PocketOptionStreamError(
                    f"Unverified Pocket Option asset: {value}"
                )
            if value not in normalized:
                normalized.append(value)
        return normalized

    async def connect(self, symbols, market="OTC", params=None):
        if params:
            raise ValueError(
                "Custom stream parameters are not supported by Pocket Option."
            )

        normalized_market = self._normalize_market(market)
        normalized_symbols = self._normalize_symbols(symbols)

        if not self.session or not self.uid or not self.is_demo:
            raise PocketOptionStreamError(
                "PO_SESSION, PO_UID and PO_IS_DEMO are required."
            )

        if self.is_demo != "1":
            raise PocketOptionStreamError(
                "Safety check failed: PO_IS_DEMO must equal 1."
            )

        try:
            numeric_uid = int(self.uid)
        except (TypeError, ValueError) as exc:
            raise PocketOptionStreamError(
                "PO_UID must be a numeric user ID."
            ) from exc

        sdk = self._load_sdk()
        client_factory = self.client_factory or sdk["client_factory"]
        client = client_factory(logger=True)
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        normalizers = {
            symbol: PocketOptionTickNormalizer(self.ASSET_MAP[symbol])
            for symbol in normalized_symbols
        }

        authorization = sdk["authorization"].model_validate({
            "session": self.session,
            "isDemo": 1,
            "uid": numeric_uid,
            "platform": 2,
            "isFastHistory": True,
            "isOptimized": True,
        })

        sdk["default_init"](
            client,
            authorization=authorization,
            sub_assets=[sdk["asset"]],
            sub_period=60,
        )

        @client.on.update_close_value()
        async def on_price(items):
            try:
                for symbol, normalizer in normalizers.items():
                    for event in normalizer.normalize_items(items):
                        await queue.put(event)
            except (PocketOptionDataError, TypeError, ValueError) as exc:
                logger.warning("Rejected Pocket Option update: %s", exc)

        try:
            logger.info(
                "Connecting to Pocket Option DEMO for %s",
                ", ".join(normalized_symbols),
            )
            await client.connect(sdk["region"])
            await asyncio.wait_for(
                client.authorized_event.wait(),
                timeout=self.connect_timeout,
            )

            while True:
                event = await queue.get()
                if event["market"] != normalized_market:
                    continue
                yield event

        except asyncio.CancelledError:
            raise
        except PocketOptionStreamError:
            raise
        except Exception as exc:
            raise PocketOptionStreamError(
                f"Pocket Option demo stream failed: {type(exc).__name__}: {exc}"
            ) from exc
        finally:
            try:
                await client.disconnect()
            except Exception:
                logger.warning(
                    "Pocket Option disconnect raised an error.",
                    exc_info=True,
                )

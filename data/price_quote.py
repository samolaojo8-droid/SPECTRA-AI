"""Read-only latest Pocket Option DEMO price snapshot.

A quote is usable only when it comes from a fresh provider tick for the exact
requested asset and market. Provider symbols are constructed dynamically so
new Pocket Option assets (including #stocks and hyphenated crypto symbols)
are not rejected merely because the SDK has no static enum attribute.
This module never imports or calls order APIs.
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import time
from datetime import datetime, timezone


class PriceQuoteError(Exception):
    """Raised when a fresh provider price cannot be verified."""


class PocketOptionPriceQuote:
    def __init__(
        self,
        session=None,
        uid=None,
        is_demo=None,
        timeout=8.0,
        max_age_seconds=3.0,
        client_factory=None,
        clock=time.time,
    ):
        self.session = (session if session is not None else os.getenv("PO_SESSION", "")).strip()
        self.uid = (uid if uid is not None else os.getenv("PO_UID", "")).strip()
        self.is_demo = (is_demo if is_demo is not None else os.getenv("PO_IS_DEMO", "")).strip()
        self.timeout = timeout
        self.max_age_seconds = max_age_seconds
        self.client_factory = client_factory
        self.clock = clock

    @staticmethod
    def _field(item, name):
        if isinstance(item, dict):
            return item.get(name)
        return getattr(item, name, None)

    @classmethod
    def _asset_name(cls, item):
        value = cls._field(item, "asset")
        if value is None:
            return ""
        value = getattr(value, "value", value)
        return str(value).strip()

    @staticmethod
    def _validate_market(market):
        if not isinstance(market, str) or market.strip().upper() not in {"NORMAL", "OTC"}:
            raise PriceQuoteError("Market must be NORMAL or OTC.")
        return market.strip().upper()

    @staticmethod
    def _validate_symbol(symbol):
        if (
            not isinstance(symbol, str)
            or not symbol.strip()
            or len(symbol.strip()) > 40
            or not re.fullmatch(r"[A-Za-z0-9#_-]+", symbol.strip())
            or not any(character.isalnum() for character in symbol.strip())
        ):
            raise PriceQuoteError("Invalid asset symbol.")
        # Preserve provider capitalization (for example UKBrent).
        return symbol.strip()

    @staticmethod
    def _provider_symbol(symbol, market):
        is_otc_suffix = symbol.lower().endswith("_otc")
        if market == "OTC":
            base = symbol[:-4] if is_otc_suffix else symbol
            return f"{base}_otc"
        if is_otc_suffix:
            raise PriceQuoteError("An OTC asset cannot be requested from NORMAL market.")
        return symbol

    def _validate_configuration(self):
        if not self.session:
            raise PriceQuoteError("PO_SESSION is not configured.")
        if not self.uid.isdigit():
            raise PriceQuoteError("PO_UID is missing or invalid.")
        if self.is_demo != "1":
            raise PriceQuoteError("Refusing price access: PO_IS_DEMO must equal 1.")
        for name, value in (("timeout", self.timeout), ("max_age_seconds", self.max_age_seconds)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise PriceQuoteError(f"{name} must be positive and finite.")

    async def get_latest(self, symbol, market="NORMAL"):
        symbol = self._validate_symbol(symbol)
        market = self._validate_market(market)
        self._validate_configuration()
        provider_symbol = self._provider_symbol(symbol, market)

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.models import Asset, AuthorizationData, ChangeAssetRequest
        except ImportError as exc:
            raise PriceQuoteError("The pocket-option SDK is not installed.") from exc

        try:
            # Asset is a dynamic StrEnum in pocket-option 0.4.0. Constructing
            # it preserves provider symbols absent from static enum attributes.
            asset = Asset(provider_symbol)
        except (TypeError, ValueError) as exc:
            raise PriceQuoteError(
                f"Pocket Option SDK cannot represent {provider_symbol}."
            ) from exc

        factory = self.client_factory or PocketOptionClient
        try:
            client = factory()
        except Exception as exc:
            raise PriceQuoteError(
                f"Unable to initialize Pocket Option price feed ({type(exc).__name__})."
            ) from exc

        authenticated = asyncio.Event()
        received = asyncio.Event()
        callback_error = {"message": None}
        result = {"quote": None}

        async def on_connect():
            authorization = AuthorizationData.model_validate({
                "session": self.session,
                "isDemo": 1,
                "uid": int(self.uid),
                "platform": 2,
                "isFastHistory": True,
                "isOptimized": True,
            })
            await client.emit.auth(authorization)

        async def on_auth(_data):
            try:
                await client.emit.subscribe_to_asset(asset)
                await client.emit.change_asset(
                    ChangeAssetRequest(asset=asset, period=60)
                )
            except Exception as exc:
                callback_error["message"] = type(exc).__name__
            finally:
                authenticated.set()

        async def on_prices(items):
            if not isinstance(items, (list, tuple)):
                items = [items]
            for item in items:
                if self._asset_name(item).casefold() != provider_symbol.casefold():
                    continue
                try:
                    timestamp = float(self._field(item, "timestamp"))
                    price = float(self._field(item, "value"))
                except (TypeError, ValueError, OverflowError):
                    continue
                if (
                    not math.isfinite(timestamp)
                    or not math.isfinite(price)
                    or timestamp <= 0
                    or price <= 0
                ):
                    continue
                result["quote"] = {
                    "symbol": symbol,
                    "market": market,
                    "provider_symbol": provider_symbol,
                    "price": price,
                    "timestamp": timestamp,
                }
                received.set()

        client.on.connect(on_connect)
        client.on.success_auth(on_auth)
        client.on.update_close_value(on_prices)

        try:
            await asyncio.wait_for(client.connect(Regions.DEMO), timeout=self.timeout)
            await asyncio.wait_for(authenticated.wait(), timeout=self.timeout)
            if callback_error["message"]:
                raise PriceQuoteError(
                    f"Pocket Option rejected the price subscription ({callback_error['message']})."
                )
            await asyncio.wait_for(received.wait(), timeout=self.timeout)
            quote = result["quote"]
            now = float(self.clock())
            age = now - quote["timestamp"]
            if age < -1.0:
                raise PriceQuoteError("Provider quote timestamp is ahead of the local clock.")
            if age > self.max_age_seconds:
                raise PriceQuoteError(
                    f"Provider price is stale ({age:.2f}s old; maximum {self.max_age_seconds:.2f}s)."
                )
            quote["age_seconds"] = max(0.0, age)
            quote["received_at"] = datetime.fromtimestamp(now, timezone.utc).isoformat()
            quote["provider"] = "pocket-option"
            quote["account_mode"] = "DEMO"
            quote["read_only"] = True
            return quote
        except asyncio.TimeoutError as exc:
            raise PriceQuoteError(
                f"Timed out waiting for a fresh Pocket Option price tick for {provider_symbol}."
            ) from exc
        except PriceQuoteError:
            raise
        except Exception as exc:
            raise PriceQuoteError(
                f"Unable to verify live Pocket Option price ({type(exc).__name__})."
            ) from exc
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

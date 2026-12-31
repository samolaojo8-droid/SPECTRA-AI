"""Read-only latest Pocket Option DEMO price snapshot.

A quote is usable only when it comes from a fresh provider tick for the exact
requested asset and market. Handles both mapping and SDK model tick payloads.
This module never imports or calls order APIs.
"""
from __future__ import annotations

import asyncio
import math
import os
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
        if not isinstance(symbol, str):
            raise PriceQuoteError("Invalid asset symbol.")
        value = symbol.strip().upper()
        if not value or len(value) > 40 or not value.replace("_", "").isalnum():
            raise PriceQuoteError("Invalid asset symbol.")
        return value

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

        provider_symbol = (
            f"{symbol[:-4] if symbol.endswith('_OTC') else symbol}_otc"
            if market == "OTC" else symbol
        )
        if market == "NORMAL" and provider_symbol.endswith("_OTC"):
            raise PriceQuoteError("An OTC asset cannot be requested from NORMAL market.")

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.models import Asset, AuthorizationData, ChangeAssetRequest
        except ImportError as exc:
            raise PriceQuoteError("The pocket-option SDK is not installed.") from exc

        try:
            asset = getattr(Asset, provider_symbol)
        except AttributeError as exc:
            raise PriceQuoteError(f"Pocket Option SDK does not support {provider_symbol}.") from exc

        factory = self.client_factory or PocketOptionClient
        client = factory()
        authenticated = asyncio.Event()
        received = asyncio.Event()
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
            await client.emit.subscribe_to_asset(asset)
            await client.emit.change_asset(
                ChangeAssetRequest(asset=asset, period=60)
            )
            authenticated.set()

        async def on_prices(items):
            if not isinstance(items, (list, tuple)):
                items = [items]
            for item in items:
                if self._asset_name(item).lower() != provider_symbol.lower():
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
            await client.connect(Regions.DEMO)
            await asyncio.wait_for(authenticated.wait(), timeout=self.timeout)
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
            raise PriceQuoteError("Timed out waiting for a fresh Pocket Option price tick.") from exc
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

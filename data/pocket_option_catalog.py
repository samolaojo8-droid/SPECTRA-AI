"""Read-only Pocket Option DEMO asset catalogue and payout discovery.

Uses the repository's existing pocket-option SDK and the updateAssets event.
Payout is read from the broker asset metadata snapshot; no order API is used.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any


class CatalogError(RuntimeError):
    """Raised when a trustworthy live DEMO catalogue cannot be obtained."""


class PocketOptionCatalog:
    def __init__(
        self,
        session: str | None = None,
        uid: str | None = None,
        is_demo: str | None = None,
        timeout: float = 45.0,
    ):
        self.session = (session if session is not None else os.getenv("PO_SESSION", "")).strip()
        self.uid = (uid if uid is not None else os.getenv("PO_UID", "")).strip()
        self.demo_flag = (is_demo if is_demo is not None else os.getenv("PO_IS_DEMO", "")).strip()
        self.timeout = timeout

    async def fetch(self) -> dict[str, Any]:
        if not self.session:
            raise CatalogError("PO_SESSION is not configured.")
        if not self.uid.isdigit():
            raise CatalogError("PO_UID is missing or invalid.")
        if self.demo_flag != "1":
            raise CatalogError("Catalogue access is DEMO-only; PO_IS_DEMO must equal 1.")
        if self.timeout <= 0:
            raise CatalogError("Catalogue timeout must be positive.")

        try:
            from pocket_option import PocketOptionClient
            from pocket_option.constants import Regions
            from pocket_option.contrib.default_init import default_init
            from pocket_option.models import Asset, AuthorizationData
        except ImportError as exc:
            raise CatalogError("The configured pocket-option SDK is not installed.") from exc

        client = PocketOptionClient(reconnection=False)
        assets_event = asyncio.Event()

        async def on_assets_update(_items):
            assets_event.set()

        authorization = AuthorizationData.model_validate({
            "session": self.session,
            "isDemo": 1,
            "uid": int(self.uid),
            "platform": 2,
            "isFastHistory": True,
            "isOptimized": True,
        })

        try:
            # default_init installs the SDK's in-memory asset store and auth
            # handlers. It does not execute trades.
            default_init(client, authorization=authorization, sub_assets=[], sub_period=60)
            client.on.assets_update(on_assets_update)
            await client.connect(Regions.DEMO)
            await client.wait_for_authorization(timeout=self.timeout)
            await asyncio.wait_for(assets_event.wait(), timeout=self.timeout)
            asset_items = await client.assets.get_assets()
        except Exception as exc:
            raise CatalogError(
                f"Pocket Option DEMO asset metadata request failed ({type(exc).__name__})."
            ) from exc
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

        retrieved_at = datetime.now(timezone.utc).isoformat()
        rows = []
        seen = set()
        for item in asset_items:
            try:
                symbol_value = item.asset
                symbol = getattr(symbol_value, "value", str(symbol_value))
                symbol = str(symbol).strip()
                is_otc = item.is_otc
                active = item.active
                asset_type_value = getattr(item.type, "value", str(item.type))
                asset_type = str(asset_type_value).strip().lower()
                payout = int(item.payout)
                if not symbol or not isinstance(is_otc, bool) or not isinstance(active, bool):
                    continue
                if not 0 <= payout <= 100 or symbol in seen:
                    continue
                seen.add(symbol)
                # Mirror MarketDataClient._provider_symbol exactly so the
                # catalogue never offers a symbol its candle adapter rejects.
                # Keep provider capitalization intact (e.g. UKBrent). The
                # SDK's Asset StrEnum dynamically represents unknown values;
                # getattr(Asset, value) only checks static member names and
                # incorrectly rejects valid dynamic symbols.
                provider_symbol = symbol.strip()
                if is_otc and not provider_symbol.lower().endswith("_otc"):
                    provider_symbol = f"{provider_symbol}_otc"
                try:
                    sdk_asset = Asset(provider_symbol)
                    sdk_model_compatible = str(sdk_asset) == provider_symbol
                except (TypeError, ValueError):
                    sdk_model_compatible = False
                sdk_symbol_declared = any(
                    member.value == provider_symbol for member in Asset
                )
                rows.append({
                    "symbol": symbol,
                    "name": str(item.label or symbol),
                    "market": "OTC" if is_otc else "NORMAL",
                    "asset_type": asset_type,
                    "is_active": active,
                    "sdk_model_compatible": sdk_model_compatible,
                    "sdk_symbol_declared": sdk_symbol_declared,
                    "payout_percent": payout,
                    "payout_verified": True,
                    "payout_source": "Pocket Option updateAssets metadata",
                    "retrieved_at": retrieved_at,
                    "source_scheduled_at": int(item.scheduled_at),
                })
            except (AttributeError, TypeError, ValueError, OverflowError):
                continue

        rows.sort(key=lambda row: (row["market"], -row["payout_percent"], row["symbol"]))
        return {
            "provider": "Pocket Option",
            "account_mode": "DEMO",
            "retrieved_at": retrieved_at,
            "assets": rows,
            "summary": {
                "total_assets": len(rows),
                "normal_assets": sum(row["market"] == "NORMAL" for row in rows),
                "otc_assets": sum(row["market"] == "OTC" for row in rows),
                "assets_with_verified_payout": sum(row["payout_verified"] for row in rows),
                "active_assets": sum(row["is_active"] for row in rows),
                "sdk_model_compatible_assets": sum(row["sdk_model_compatible"] for row in rows),
                "sdk_declared_assets": sum(row["sdk_symbol_declared"] for row in rows),
            },
            "research_only": True,
            "trading_enabled": False,
            "orders_placed": False,
        }


def payout_matches(payout: int | None, minimum: int, maximum: int) -> bool:
    """Fail closed: assets without a verified payout never match a range."""
    if not 0 <= minimum <= maximum <= 100:
        raise ValueError("Payout range must satisfy 0 <= minimum <= maximum <= 100.")
    if isinstance(payout, bool) or not isinstance(payout, int):
        return False
    return minimum <= payout <= maximum


def filter_catalog(catalog: dict, market: str, minimum: int, maximum: int) -> list[dict]:
    """Filter one fresh catalogue snapshot by market and verified payout."""
    market = str(market).strip().upper()
    if market not in {"NORMAL", "OTC"}:
        raise ValueError("market must be NORMAL or OTC")
    if not 0 <= minimum <= maximum <= 100:
        raise ValueError("Invalid payout range.")
    assets = catalog.get("assets")
    if not isinstance(assets, list):
        raise CatalogError("Catalogue has no valid assets list.")
    return [
        dict(asset) for asset in assets
        if isinstance(asset, dict)
        and asset.get("market") == market
        and asset.get("is_active") is True
        and asset.get("sdk_model_compatible") is True
        and asset.get("payout_verified") is True
        and payout_matches(asset.get("payout_percent"), minimum, maximum)
    ]

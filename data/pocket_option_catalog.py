"""Read-only Pocket Option DEMO asset catalogue and payout discovery.

This module uses BinaryOptionsToolsV2's documented active_assets()/payouts()
methods. It never imports or calls order-execution methods.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any


class CatalogError(RuntimeError):
    """Raised when a trustworthy live DEMO catalogue cannot be obtained."""


class PocketOptionCatalog:
    def __init__(self, session: str | None = None, is_demo: str | None = None):
        self.session = (session if session is not None else os.getenv("PO_SESSION", "")).strip()
        self.demo_flag = (is_demo if is_demo is not None else os.getenv("PO_IS_DEMO", "")).strip()

    async def fetch(self) -> dict[str, Any]:
        if not self.session:
            raise CatalogError("PO_SESSION is not configured.")
        if self.demo_flag != "1":
            raise CatalogError("Catalogue access is DEMO-only; PO_IS_DEMO must equal 1.")

        try:
            from BinaryOptionsToolsV2 import PocketOptionAsync
        except ImportError as exc:
            raise CatalogError("BinaryOptionsToolsV2 is not installed.") from exc

        try:
            async with PocketOptionAsync(self.session) as client:
                await client.wait_for_assets(timeout=45.0)
                # is_demo() is synchronous on PocketOptionAsync.
                if client.is_demo() is not True:
                    raise CatalogError("SDK session did not verify as DEMO; refusing catalogue access.")

                active = await client.active_assets()
                payouts = await client.payouts()
        except CatalogError:
            raise
        except Exception as exc:
            raise CatalogError(
                f"Pocket Option DEMO catalogue request failed ({type(exc).__name__})."
            ) from exc

        if not isinstance(active, list) or not isinstance(payouts, dict):
            raise CatalogError("Pocket Option returned an invalid asset or payout catalogue.")

        retrieved_at = datetime.now(timezone.utc).isoformat()
        rows = []
        seen = set()

        for item in active:
            if not isinstance(item, dict):
                continue
            symbol = item.get("symbol")
            if not isinstance(symbol, str) or not symbol.strip():
                continue
            symbol = symbol.strip()
            if symbol in seen:
                continue
            seen.add(symbol)

            is_otc = item.get("is_otc")
            if not isinstance(is_otc, bool):
                continue
            market = "OTC" if is_otc else "NORMAL"
            raw_payout = payouts.get(symbol)
            if raw_payout is None:
                raw_payout = item.get("payout")
            try:
                payout = int(raw_payout) if raw_payout is not None else None
            except (TypeError, ValueError, OverflowError):
                payout = None
            if payout is not None and not 0 <= payout <= 100:
                payout = None

            rows.append({
                "symbol": symbol,
                "name": str(item.get("name") or symbol),
                "market": market,
                "is_active": item.get("is_active") is not False,
                "payout_percent": payout,
                "payout_verified": payout is not None,
                "retrieved_at": retrieved_at,
            })

        rows.sort(key=lambda row: (row["market"], -(row["payout_percent"] or -1), row["symbol"]))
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
            },
            "research_only": True,
            "trading_enabled": False,
            "orders_placed": False,
        }


def payout_matches(payout: int | None, minimum: int, maximum: int) -> bool:
    """Fail closed: assets without a verified payout never match a range."""
    if payout is None:
        return False
    if isinstance(payout, bool) or not isinstance(payout, int):
        return False
    if not 0 <= minimum <= maximum <= 100:
        raise ValueError("Payout range must satisfy 0 <= minimum <= maximum <= 100.")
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
        and asset.get("payout_verified") is True
        and payout_matches(asset.get("payout_percent"), minimum, maximum)
    ]

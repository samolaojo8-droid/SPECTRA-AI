"""Read-only cross-market QUICK SCAN for qualified four-component setups."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Awaitable, Callable

from data.pocket_option_catalog import filter_catalog


REQUIRED_CHECKS = {
    "ema20",
    "ema50",
    "rsi14",
    "williams_fractals",
}


def quick_scan_min_payout() -> int:
    """Return the configured minimum payout (default 70%)."""
    raw = os.getenv("QUICK_SCAN_MIN_PAYOUT", "70")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("QUICK_SCAN_MIN_PAYOUT must be an integer from 0 to 100.") from exc
    if not 0 <= value <= 100:
        raise ValueError("QUICK_SCAN_MIN_PAYOUT must be between 0 and 100.")
    return value


async def run_quick_scan(
    catalog: dict[str, Any],
    analysis_runner: Callable[..., Awaitable[dict[str, Any]]],
    *,
    minimum_payout: int = 70,
    max_assets: int | None = None,
    concurrency: int = 4,
) -> dict[str, Any]:
    """Analyse payout-qualified NORMAL and OTC assets; never relax strategy rules.

    Candidates are ranked by verified payout only after all four baseline
    components qualify. A payout ranking is not a prediction of win probability.
    """
    if isinstance(minimum_payout, bool) or not isinstance(minimum_payout, int) or not 0 <= minimum_payout <= 100:
        raise ValueError("minimum_payout must be an integer from 0 to 100.")
    if max_assets is not None and (isinstance(max_assets, bool) or not isinstance(max_assets, int) or max_assets < 1):
        raise ValueError("max_assets must be None or a positive integer.")
    if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency < 1:
        raise ValueError("concurrency must be a positive integer.")

    # Reserve a quota for each market so a high-payout NORMAL catalogue
    # cannot crowd every OTC asset (or vice versa) out of the scan.
    selected = []
    assets_available = 0
    raw_assets = catalog.get("assets")
    if not isinstance(raw_assets, list):
        raise ValueError("Catalogue has no valid assets list.")
    market_stats = {
        market: {
            "catalogue": 0,
            "active": 0,
            "supported": 0,
            "eligible": 0,
            "scanned": 0,
            "qualified": 0,
            "rejected_inactive": 0,
            "rejected_unsupported": 0,
            "rejected_type": 0,
            "rejected_payout_unverified": 0,
            "rejected_payout_below_minimum": 0,
            "analysis_errors": 0,
            "strategy_rejections": 0,
        }
        for market in ("NORMAL", "OTC")
    }
    for row in raw_assets:
        if not isinstance(row, dict):
            continue
        market = str(row.get("market", "")).strip().upper()
        if market not in market_stats:
            continue
        stats = market_stats[market]
        stats["catalogue"] += 1
        if row.get("is_active") is True:
            stats["active"] += 1
        else:
            stats["rejected_inactive"] += 1
        if row.get("sdk_supported") is True:
            stats["supported"] += 1
        else:
            stats["rejected_unsupported"] += 1
        if row.get("asset_type") not in {"currency", "commodity"}:
            stats["rejected_type"] += 1
        if row.get("payout_verified") is not True:
            stats["rejected_payout_unverified"] += 1
        elif (
            isinstance(row.get("payout_percent"), int)
            and not isinstance(row.get("payout_percent"), bool)
            and row["payout_percent"] < minimum_payout
        ):
            stats["rejected_payout_below_minimum"] += 1

    for market in ("NORMAL", "OTC"):
        market_assets = filter_catalog(catalog, market, minimum_payout, 100)
        market_assets.sort(
            key=lambda item: (-item["payout_percent"], item["symbol"])
        )
        market_stats[market]["eligible"] = len(market_assets)
        assets_available += len(market_assets)
        market_selected = market_assets if max_assets is None else market_assets[:max_assets]
        market_stats[market]["scanned"] = len(market_selected)
        selected.extend(market_selected)

    selected.sort(
        key=lambda item: (-item["payout_percent"], item["market"], item["symbol"])
    )
    semaphore = asyncio.Semaphore(concurrency)

    async def evaluate(asset: dict[str, Any]) -> dict[str, Any]:
        async with semaphore:
            try:
                result = await analysis_runner(
                    symbol=asset["symbol"],
                    market=asset["market"],
                )
            except Exception as exc:
                market_stats[asset["market"]]["analysis_errors"] += 1
                return {
                    "symbol": asset["symbol"],
                    "market": asset["market"],
                    "payout_percent": asset["payout_percent"],
                    "qualified": False,
                    "rejection_reason": "analysis_error",
                    "error": type(exc).__name__,
                }

        strategy = result.get("strategy") or {}
        checks = strategy.get("checks") or {}
        all_checks_passed = (
            set(checks) == REQUIRED_CHECKS
            and all(
                isinstance(checks.get(name), dict)
                and checks[name].get("passed") is True
                for name in REQUIRED_CHECKS
            )
        )
        qualified = (
            result.get("status") == "SUCCESS"
            and result.get("qualified") is True
            and result.get("signal_ready") is True
            and result.get("signal") in {"BUY", "SELL"}
            and result.get("score") == 100
            and all_checks_passed
        )
        failed_checks = [
            name for name in REQUIRED_CHECKS
            if not isinstance(checks.get(name), dict)
            or checks[name].get("passed") is not True
        ]
        if not qualified:
            market_stats[asset["market"]]["strategy_rejections"] += 1
        return {
            "symbol": asset["symbol"],
            "market": asset["market"],
            "payout_percent": asset["payout_percent"],
            "signal": result.get("signal") if qualified else "WAIT",
            "score": result.get("score", 0),
            "qualified": qualified,
            "rejection_reason": None if qualified else "strategy_or_analysis_not_qualified",
            "failed_checks": failed_checks,
            "retrieved_at": result.get("retrieved_at"),
            "checks": checks,
        }

    results = await asyncio.gather(*(evaluate(asset) for asset in selected))
    qualified = [item for item in results if item["qualified"]]
    qualified.sort(
        key=lambda item: (
            -item["payout_percent"],
            item["market"],
            item["symbol"],
        )
    )
    for item in qualified:
        market_stats[item["market"]]["qualified"] += 1

    return {
        "assets_available": assets_available,
        "assets_scanned": len(selected),
        "assets_skipped_by_limit": max(0, assets_available - len(selected)),
        "market_stats": market_stats,
        "minimum_payout": minimum_payout,
        "qualified_count": len(qualified),
        "qualified": qualified,
        "results": results,
        "catalog_retrieved_at": catalog.get("retrieved_at"),
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
    }

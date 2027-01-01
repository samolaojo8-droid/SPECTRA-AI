"""Read-only cross-market scan using dynamic payout snapshots and strict confluence."""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

REQUIRED_CHECKS = {"ema20", "ema50", "rsi14", "williams_fractals"}


def quick_scan_min_payout() -> int:
    """Compatibility setting: no fixed payout floor is applied (zero)."""
    return 0


async def run_quick_scan(
    catalog: dict[str, Any],
    analysis_runner: Callable[..., Awaitable[dict[str, Any]]],
    *,
    minimum_payout: int | None = None,
    max_assets: int | None = None,
    concurrency: int = 4,
) -> dict[str, Any]:
    """Analyse every active SDK-compatible asset; payout is context, not a filter.

    minimum_payout is retained as a backwards-compatible argument but is
    intentionally ignored. A payout snapshot can change at any time and must
    never permanently remove an asset from the research universe.
    """
    if max_assets is not None and (
        isinstance(max_assets, bool) or not isinstance(max_assets, int) or max_assets < 1
    ):
        raise ValueError("max_assets must be None or a positive integer.")
    if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency < 1:
        raise ValueError("concurrency must be a positive integer.")

    raw_assets = catalog.get("assets")
    if not isinstance(raw_assets, list):
        raise ValueError("Catalogue has no valid assets list.")

    stats = {
        market: {
            "catalogue": 0, "active": 0, "model_compatible": 0,
            "eligible": 0, "scanned": 0, "qualified": 0,
            "rejected_inactive": 0, "rejected_model_incompatible": 0,
            "payout_verified": 0, "payout_unverified": 0,
            "analysis_errors": 0, "strategy_rejections": 0,
        }
        for market in ("NORMAL", "OTC")
    }

    candidates = []
    for row in raw_assets:
        if not isinstance(row, dict):
            continue
        market = str(row.get("market", "")).strip().upper()
        if market not in stats:
            continue
        item_stats = stats[market]
        item_stats["catalogue"] += 1
        if row.get("is_active") is not True:
            item_stats["rejected_inactive"] += 1
            continue
        item_stats["active"] += 1
        if row.get("sdk_model_compatible") is not True:
            item_stats["rejected_model_incompatible"] += 1
            continue
        item_stats["model_compatible"] += 1
        if row.get("payout_verified") is True:
            item_stats["payout_verified"] += 1
        else:
            item_stats["payout_unverified"] += 1
        candidates.append(dict(row))

    # Deterministic, payout-neutral ordering prevents high-payout assets from
    # monopolising scan capacity when max_assets is configured.
    candidates.sort(key=lambda item: (item["market"], item["symbol"]))
    for market in stats:
        market_candidates = [item for item in candidates if item["market"] == market]
        stats[market]["eligible"] = len(market_candidates)
        selected_market = market_candidates if max_assets is None else market_candidates[:max_assets]
        stats[market]["scanned"] = len(selected_market)

    selected = []
    for market in ("NORMAL", "OTC"):
        market_candidates = [item for item in candidates if item["market"] == market]
        selected.extend(market_candidates if max_assets is None else market_candidates[:max_assets])

    semaphore = asyncio.Semaphore(concurrency)

    async def evaluate(asset: dict[str, Any]) -> dict[str, Any]:
        market = asset["market"]
        payout = asset.get("payout_percent") if asset.get("payout_verified") is True else None
        common = {
            "symbol": asset["symbol"],
            "market": market,
            "payout_percent": payout,
            "payout_verified": asset.get("payout_verified") is True,
            "payout_snapshot_at": asset.get("retrieved_at") or catalog.get("retrieved_at"),
        }
        async with semaphore:
            try:
                result = await analysis_runner(symbol=asset["symbol"], market=market)
            except Exception as exc:
                stats[market]["analysis_errors"] += 1
                return {
                    **common, "qualified": False, "signal": "WAIT",
                    "rejection_reason": "analysis_error", "error": type(exc).__name__,
                }

        checks = (result.get("strategy") or {}).get("checks") or {}
        all_checks_passed = (
            set(checks) == REQUIRED_CHECKS
            and all(isinstance(checks.get(name), dict) and checks[name].get("passed") is True
                    for name in REQUIRED_CHECKS)
        )
        qualified = (
            result.get("status") == "SUCCESS"
            and result.get("qualified") is True
            and result.get("signal_ready") is True
            and result.get("signal") in {"BUY", "SELL"}
            and result.get("score") == 100
            and all_checks_passed
        )
        if not qualified:
            stats[market]["strategy_rejections"] += 1
        failed_checks = [
            name for name in REQUIRED_CHECKS
            if not isinstance(checks.get(name), dict) or checks[name].get("passed") is not True
        ]
        return {
            **common,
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
    qualified.sort(key=lambda item: (item["market"], item["symbol"]))
    for item in qualified:
        stats[item["market"]]["qualified"] += 1

    return {
        "assets_available": len(candidates),
        "assets_scanned": len(selected),
        "assets_skipped_by_limit": len(candidates) - len(selected),
        "market_stats": stats,
        "payout_policy": "dynamic_snapshot_context_only_no_fixed_asset_threshold",
        "qualified_count": len(qualified),
        "qualified": qualified,
        "results": results,
        "catalog_retrieved_at": catalog.get("retrieved_at"),
        "research_only": True,
        "trading_enabled": False,
        "orders_placed": False,
    }

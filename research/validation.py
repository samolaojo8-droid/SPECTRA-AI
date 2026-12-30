from __future__ import annotations

import math
from typing import Any


class ResearchValidator:
    """Statistical checks for historical binary-options backtests.

    Validation is performed independently for each expiration. Outcomes
    from different expirations of the same signal must not be pooled.
    This module does not establish profitability or predict future results.
    """

    Z_SCORE_95 = 1.96

    def __init__(self, minimum_trades: int = 100):
        if isinstance(minimum_trades, bool) or not isinstance(minimum_trades, int) or minimum_trades < 1:
            raise ValueError("minimum_trades must be a positive integer")
        self.minimum_trades = minimum_trades

    @staticmethod
    def wilson_interval(wins: int, losses: int, confidence_z: float = 1.96) -> dict[str, float | None]:
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in (wins, losses)):
            raise ValueError("Wins and losses must be non-negative integers")
        if isinstance(confidence_z, bool) or not isinstance(confidence_z, (int, float)) or not math.isfinite(confidence_z) or confidence_z <= 0:
            raise ValueError("confidence_z must be a positive finite number")
        total = wins + losses
        if total == 0:
            return {"lower_percent": None, "upper_percent": None}
        observed_rate = wins / total
        z_squared = confidence_z ** 2
        denominator = 1 + z_squared / total
        center = (observed_rate + z_squared / (2 * total)) / denominator
        margin = confidence_z * math.sqrt(
            observed_rate * (1 - observed_rate) / total + z_squared / (4 * total ** 2)
        ) / denominator
        return {
            "lower_percent": round(max(0.0, center - margin) * 100, 2),
            "upper_percent": round(min(1.0, center + margin) * 100, 2),
        }

    def validate(self, performance: dict[str, Any]) -> dict[str, Any]:
        summary = performance.get("summary", {})
        counts = {
            "wins": int(summary.get("wins", 0)),
            "losses": int(summary.get("losses", 0)),
            "pushes": int(summary.get("pushes", 0)),
            "unavailable": int(summary.get("unavailable", 0)),
        }
        if any(value < 0 for value in counts.values()):
            raise ValueError("Performance counts cannot be negative")
        decisive = counts["wins"] + counts["losses"]
        total = sum(counts.values())
        if summary.get("decisive_trades") is not None and int(summary["decisive_trades"]) != decisive:
            raise ValueError("Reported decisive trade count does not match wins + losses")
        if summary.get("total") is not None and int(summary["total"]) != total:
            raise ValueError("Reported total does not match outcome counts")

        enough_data = decisive >= self.minimum_trades
        warnings = []
        if decisive == 0:
            warnings.append("No decisive outcomes are available.")
        if not enough_data and decisive:
            warnings.append(f"Only {decisive} decisive outcomes. At least {self.minimum_trades} are required.")
        if counts["unavailable"]:
            warnings.append(f'{counts["unavailable"]} outcomes were unavailable and excluded from the win-rate calculation.')
        if counts["pushes"]:
            warnings.append(f'{counts["pushes"]} push outcomes were excluded from the win-rate calculation.')

        return {
            "status": "SAMPLE_SIZE_MET" if enough_data else "INSUFFICIENT_DATA",
            "sample_size": decisive,
            "minimum_required": self.minimum_trades,
            "win_rate_percent": round(counts["wins"] / decisive * 100, 2) if decisive else None,
            "confidence_interval_95": self.wilson_interval(counts["wins"], counts["losses"]),
            "checks": {"minimum_sample": enough_data, "valid_win_rate": decisive > 0},
            "warnings": warnings,
            "interpretation": (
                "The Wilson interval is a simple binomial interval. It does not adjust for "
                "temporal dependence between nearby signals, strategy selection, market-regime "
                "bias, execution delays, payout rules, or settlement differences."
            ),
        }

    def validate_by_expiration(self, performance: dict[str, Any]) -> dict[str, Any]:
        groups = performance.get("by_expiration", {})
        results = {}
        for expiration, stats in sorted(groups.items()):
            results[str(expiration)] = self.validate({"summary": stats})
        return results

    @staticmethod
    def aggregate_validation_notice() -> dict[str, Any]:
        return {
            "status": "NOT_APPLICABLE_CROSS_EXPIRY",
            "sample_size": None,
            "minimum_required": None,
            "win_rate_percent": None,
            "confidence_interval_95": {"lower_percent": None, "upper_percent": None},
            "checks": {"minimum_sample": False, "valid_win_rate": False},
            "warnings": [
                "Outcomes from different expirations of the same signal are correlated and are not pooled for sample-size validation.",
                "Use validation_by_expiration for separate expiration assessments.",
            ],
        }

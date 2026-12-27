from __future__ import annotations

import math
from typing import Any


class ResearchValidator:
    """
    Statistical checks for historical binary-options backtests.

    This module does not establish profitability or predict future results.
    """

    Z_SCORE_95 = 1.96

    def __init__(self, minimum_trades: int = 100):
        if minimum_trades < 1:
            raise ValueError("minimum_trades must be at least 1")

        self.minimum_trades = minimum_trades

    @staticmethod
    def wilson_interval(
        wins: int,
        losses: int,
        confidence_z: float = 1.96,
    ) -> dict[str, float | None]:

        if wins < 0 or losses < 0:
            raise ValueError("Wins and losses cannot be negative")

        total = wins + losses

        if total == 0:
            return {
                "lower_percent": None,
                "upper_percent": None,
            }

        if confidence_z <= 0:
            raise ValueError("confidence_z must be positive")

        observed_rate = wins / total
        z_squared = confidence_z ** 2

        denominator = 1 + z_squared / total

        center = (
            observed_rate + z_squared / (2 * total)
        ) / denominator

        margin = (
            confidence_z
            * math.sqrt(
                (
                    observed_rate * (1 - observed_rate)
                    / total
                )
                + z_squared / (4 * total ** 2)
            )
            / denominator
        )

        return {
            "lower_percent": round(
                max(0.0, center - margin) * 100, 2
            ),
            "upper_percent": round(
                min(1.0, center + margin) * 100, 2
            ),
        }

    def validate(self, performance: dict[str, Any]) -> dict[str, Any]:

        summary = performance.get("summary", {})

        wins = int(summary.get("wins", 0))
        losses = int(summary.get("losses", 0))
        pushes = int(summary.get("pushes", 0))
        unavailable = int(summary.get("unavailable", 0))

        values = [wins, losses, pushes, unavailable]

        if any(value < 0 for value in values):
            raise ValueError("Performance counts cannot be negative")

        decisive = wins + losses
        total = sum(values)

        reported_decisive = summary.get("decisive_trades")

        if reported_decisive is not None:
            if int(reported_decisive) != decisive:
                raise ValueError(
                    "Reported decisive trade count does not match "
                    "wins + losses"
                )

        reported_total = summary.get("total")

        if reported_total is not None:
            if int(reported_total) != total:
                raise ValueError(
                    "Reported total does not match outcome counts"
                )

        if decisive == 0:
            return {
                "status": "INSUFFICIENT_DATA",
                "sample_size": 0,
                "minimum_required": self.minimum_trades,
                "win_rate_percent": None,
                "confidence_interval_95": {
                    "lower_percent": None,
                    "upper_percent": None,
                },
                "checks": {
                    "minimum_sample": False,
                    "valid_win_rate": False,
                },
                "warnings": [
                    "No decisive outcomes are available."
                ],
            }

        win_rate = wins / decisive * 100

        interval = self.wilson_interval(wins, losses)

        enough_data = decisive >= self.minimum_trades

        warnings = []

        if not enough_data:
            warnings.append(
                f"Only {decisive} decisive outcomes. "
                f"At least {self.minimum_trades} are required."
            )

        if unavailable:
            warnings.append(
                f"{unavailable} outcomes were unavailable "
                "and excluded from the win-rate calculation."
            )

        if pushes:
            warnings.append(
                f"{pushes} push outcomes were excluded "
                "from the win-rate calculation."
            )

        return {
            "status": (
                "SAMPLE_SIZE_MET"
                if enough_data
                else "INSUFFICIENT_DATA"
            ),
            "sample_size": decisive,
            "minimum_required": self.minimum_trades,
            "win_rate_percent": round(win_rate, 2),
            "confidence_interval_95": interval,
            "checks": {
                "minimum_sample": enough_data,
                "valid_win_rate": True,
            },
            "warnings": warnings,
            "interpretation": (
                "The confidence interval describes statistical "
                "uncertainty in the observed win rate. It does not "
                "account for selection bias, changing market conditions, "
                "execution delays, or platform payout rules."
            ),
        }
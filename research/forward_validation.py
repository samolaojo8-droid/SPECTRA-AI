"""Evaluate fixed indicator filters on a newly collected future dataset.

The original four-component signal generator remains unchanged. Extended
indicators are calculated point-in-time for diagnostics, then used only to
filter baseline signals in this research report.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from research.validation import ResearchValidator


def _number(row: dict[str, Any], key: str) -> float | None:
    value = (row.get("diagnostics") or {}).get(key)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _eligible(records: list[dict[str, Any]], expiry_seconds: int):
    ordered = sorted(
        (dict(row) for row in records if row.get("signal_time") is not None),
        key=lambda row: int(row["signal_time"]),
    )
    kept: list[dict[str, Any]] = []
    last_end: int | None = None
    seen: set[int] = set()
    excluded = 0
    for row in ordered:
        try:
            timestamp = int(row["signal_time"])
        except (TypeError, ValueError, OverflowError):
            excluded += 1
            continue
        if timestamp in seen or (last_end is not None and timestamp < last_end):
            excluded += 1
            continue
        seen.add(timestamp)
        kept.append(row)
        last_end = timestamp + expiry_seconds
    return kept, excluded


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(row.get("status") == "EVALUATED" and row.get("result") == "WIN" for row in rows)
    losses = sum(row.get("status") == "EVALUATED" and row.get("result") == "LOSS" for row in rows)
    pushes = sum(row.get("status") == "EVALUATED" and row.get("result") == "PUSH" for row in rows)
    unavailable = sum(row.get("status") != "EVALUATED" for row in rows)
    decisive = wins + losses
    return {
        "records": len(rows),
        "decisive": decisive,
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "unavailable": unavailable,
        "win_rate_percent": round(wins / decisive * 100, 2) if decisive else None,
        "confidence_interval_95": ResearchValidator.wilson_interval(wins, losses),
    }


def _adx_pass(row: dict[str, Any]) -> bool:
    value = _number(row, "adx14")
    return value is not None and value >= 20.0


def _bollinger_pass(row: dict[str, Any]) -> bool:
    price = _number(row, "price")
    middle = _number(row, "bollinger_middle")
    upper = _number(row, "bollinger_upper")
    lower = _number(row, "bollinger_lower")
    if None in (price, middle, upper, lower):
        return False
    if row.get("signal") == "BUY":
        return middle <= price <= upper
    if row.get("signal") == "SELL":
        return lower <= price <= middle
    return False


def _rules() -> list[tuple[str, str, Callable[[dict[str, Any]], bool]]]:
    return [
        ("A_BASELINE_4", "Unfiltered original EMA20 + EMA50 + RSI14 + confirmed Williams Fractals baseline.", lambda row: True),
        ("B_BASELINE_PLUS_ADX", "Original baseline filtered by ADX14 >= 20.", _adx_pass),
        ("C_BASELINE_PLUS_BOLLINGER", "Original baseline filtered by directional Bollinger Bands (20,2) position.", _bollinger_pass),
        ("D_BASELINE_PLUS_ADX_BOLLINGER", "Original baseline filtered by ADX14 >= 20 and directional Bollinger position.", lambda row: _adx_pass(row) and _bollinger_pass(row)),
    ]


class ForwardValidationEngine:
    """Compare the unchanged baseline with predeclared filters on future data."""

    def __init__(
        self,
        minimum_decisive: int = 30,
        full_validation_minimum: int = 100,
        expiry_seconds: int = 60,
    ):
        if isinstance(minimum_decisive, bool) or not isinstance(minimum_decisive, int) or minimum_decisive < 1:
            raise ValueError("minimum_decisive must be a positive integer.")
        if isinstance(full_validation_minimum, bool) or not isinstance(full_validation_minimum, int) or full_validation_minimum < minimum_decisive:
            raise ValueError("full_validation_minimum must be an integer at least as large as minimum_decisive.")
        if isinstance(expiry_seconds, bool) or not isinstance(expiry_seconds, int) or expiry_seconds <= 0:
            raise ValueError("expiry_seconds must be a positive integer.")
        self.minimum_decisive = minimum_decisive
        self.full_validation_minimum = full_validation_minimum
        self.expiry_seconds = expiry_seconds

    def generate(
        self,
        records: list[dict[str, Any]],
        *,
        symbol: str,
        market: str,
        timeframe: str,
        dataset_sha256: str,
        forward_start_time: int,
        forward_end_time: int,
        warmup_candles: int,
        forward_candles: int,
        candidate_records: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        future_records = [
            row for row in records
            if row.get("signal_time") is not None
            and forward_start_time <= int(row["signal_time"]) <= forward_end_time
        ]
        non_overlapping, overlap_excluded = _eligible(future_records, self.expiry_seconds)
        diagnostic_rows = [
            row for row in non_overlapping
            if (row.get("diagnostics") or {}).get("available") is True
        ]
        baseline = _stats(non_overlapping)
        matched_baseline = _stats(diagnostic_rows)

        experiments = []
        for name, description, rule in _rules():
            selected = [row for row in diagnostic_rows if rule(row)]
            candidate_stats = _stats(selected)
            sufficient = (
                matched_baseline["decisive"] >= self.minimum_decisive
                and candidate_stats["decisive"] >= self.minimum_decisive
            )
            full_sample = (
                matched_baseline["decisive"] >= self.full_validation_minimum
                and candidate_stats["decisive"] >= self.full_validation_minimum
            )
            base_rate = matched_baseline["win_rate_percent"]
            candidate_rate = candidate_stats["win_rate_percent"]
            experiments.append({
                "name": name,
                "description": description,
                "matched_baseline": matched_baseline,
                "candidate": candidate_stats,
                "signals_retained_percent": (
                    round(len(selected) / len(diagnostic_rows) * 100, 2)
                    if diagnostic_rows else None
                ),
                "missing_diagnostics_excluded": len(non_overlapping) - len(diagnostic_rows),
                "win_rate_delta_percentage_points": (
                    round(candidate_rate - base_rate, 2)
                    if sufficient and base_rate is not None and candidate_rate is not None
                    else None
                ),
                "minimum_sample_met": sufficient,
                "full_validation_sample_met": full_sample,
                "status": "PRELIMINARY_FORWARD_RESULT" if sufficient else "INSUFFICIENT_DECISIVE_SAMPLE",
                "adoption": "NOT_AUTOMATICALLY_APPROVED",
            })

        candidate_future = [
            dict(row) for row in (candidate_records or [])
            if row.get("signal_time") is not None
            and forward_start_time <= int(row["signal_time"]) <= forward_end_time
        ]
        candidate_non_overlapping, candidate_overlap_excluded = _eligible(
            candidate_future, self.expiry_seconds
        )
        seven_stats = _stats(candidate_non_overlapping)
        seven_sufficient = (
            baseline["decisive"] >= self.minimum_decisive
            and seven_stats["decisive"] >= self.minimum_decisive
        )
        seven_full = (
            baseline["decisive"] >= self.full_validation_minimum
            and seven_stats["decisive"] >= self.full_validation_minimum
        )
        seven_delta = (
            round(seven_stats["win_rate_percent"] - baseline["win_rate_percent"], 2)
            if seven_sufficient and baseline["win_rate_percent"] is not None
            and seven_stats["win_rate_percent"] is not None else None
        )

        return {
            "application": "SPECTRA-AI",
            "report_type": "FORWARD_RESEARCH_VALIDATION",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "research_only": True,
            "trading_enabled": False,
            "orders_placed": False,
            "baseline_strategy_modified": False,
            "dataset": {
                "provider": "pocket-option",
                "account_mode": "DEMO",
                "symbol": symbol.upper(),
                "market": market.upper(),
                "timeframe": timeframe,
                "sha256": dataset_sha256,
                "forward_start_time": forward_start_time,
                "forward_end_time": forward_end_time,
                "warmup_candles": warmup_candles,
                "forward_candles": forward_candles,
            },
            "method": {
                "evaluation_scope": "ONLY_SIGNALS_WHOSE_ENTRY_TIME_FELL_WITHIN_THE_NEW_FORWARD_WINDOW",
                "expiry_seconds": self.expiry_seconds,
                "preliminary_minimum_decisive_per_comparison": self.minimum_decisive,
                "full_validation_minimum_decisive_per_comparison": self.full_validation_minimum,
                "overlapping_or_duplicate_signals_excluded": overlap_excluded,
                "missing_diagnostics_excluded_from_filter_comparisons": True,
                "matched_baseline_used_for_all_four_filter_variants": True,
                "pushes_excluded_from_win_rate": True,
                "confidence_interval": "95% Wilson; does not correct for temporal dependence",
                "filters": {
                    "ADX14": "ADX >= 20",
                    "Bollinger_20_2": "BUY price between middle and upper band; SELL price between lower and middle band",
                    "combined": "ADX14 >= 20 AND directional Bollinger position",
                },
            },
            "baseline": baseline,
            "matched_baseline_for_filter_comparisons": matched_baseline,
            "experiments": experiments,
            "seven_component_candidate": {
                "strategy": "EMA20 + EMA50 + RSI14 + confirmed Williams Fractals + ADX14 + MACD(12,26,9) + Bollinger Bands(20,2)",
                "statistics": seven_stats,
                "win_rate_delta_vs_four_component_baseline_percentage_points": seven_delta,
                "overlapping_or_duplicate_signals_excluded": candidate_overlap_excluded,
                "minimum_sample_met": seven_sufficient,
                "full_validation_sample_met": seven_full,
                "status": "PRELIMINARY_FORWARD_RESULT" if seven_sufficient else "INSUFFICIENT_DECISIVE_SAMPLE",
                "research_only": True,
                "production_enabled": False,
                "adoption": "NOT_APPROVED",
            },
            "payout_reference_only": {
                "actual_payout_used": None,
                "note": "No verified payout feed was available. Break-even rates are reference scenarios, not measured returns.",
                "break_even_win_rate_percent": {
                    "70_percent_payout": 58.82,
                    "80_percent_payout": 55.56,
                    "90_percent_payout": 52.63,
                },
                "formula": "1 / (1 + payout_decimal) * 100",
            },
            "evidence_level": (
                "FULL_SAMPLE_THRESHOLD_MET"
                if matched_baseline["decisive"] >= self.full_validation_minimum
                else "PRELIMINARY_ONLY_MORE_FUTURE_OBSERVATIONS_REQUIRED"
            ),
            "decision": (
                "NO_FILTER_ADOPTED. Compare the four predeclared configurations on this "
                "new future window; require repeated independent samples and payout-aware "
                "evaluation before any strategy change."
            ),
        }

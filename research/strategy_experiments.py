"""Chronological, research-only experiments against the unchanged SPECTRA baseline.

This module evaluates predeclared diagnostic filters on a later time segment.
Because candidate ideas were informed by earlier exploratory results, the
holdout is labelled exploratory and is NOT an independent confirmation.
No strategy code or signal generation is changed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable


def _decisive(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row for row in records
        if row.get("status", "EVALUATED") == "EVALUATED"
        and row.get("result") in ("WIN", "LOSS")
    ]


def _stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    decisive = _decisive(records)
    wins = sum(row.get("result") == "WIN" for row in decisive)
    losses = len(decisive) - wins
    return {
        "records": len(records),
        "decisive": len(decisive),
        "wins": wins,
        "losses": losses,
        "pushes": sum(row.get("result") == "PUSH" for row in records),
        "win_rate_percent": round(100 * wins / len(decisive), 2) if decisive else None,
    }


def _diagnostic(row: dict[str, Any], key: str) -> float | None:
    value = (row.get("diagnostics") or {}).get(key)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _has_diagnostics(row: dict[str, Any]) -> bool:
    diag = row.get("diagnostics") or {}
    return bool(diag.get("available"))


def _sort_and_deduplicate(records: list[dict[str, Any]], expiry_seconds: int):
    """Keep one chronologically ordered observation per non-overlapping expiry.

    Signals with missing timestamps or duplicate timestamps are excluded.
    The next retained signal must start no earlier than the previous signal's
    expiry. This prevents overlapping one-minute outcomes being counted as
    independent experiments.
    """
    ordered = sorted(
        (dict(row) for row in records if row.get("signal_time") is not None),
        key=lambda row: int(row["signal_time"]),
    )
    kept = []
    last_end = None
    seen_times = set()
    excluded = 0
    for row in ordered:
        timestamp = int(row["signal_time"])
        if timestamp in seen_times or (last_end is not None and timestamp < last_end):
            excluded += 1
            continue
        seen_times.add(timestamp)
        kept.append(row)
        last_end = timestamp + expiry_seconds
    return kept, excluded


def _directional_macd_pass(row: dict[str, Any]) -> bool:
    macd = _diagnostic(row, "macd")
    signal_line = _diagnostic(row, "macd_signal")
    if macd is None or signal_line is None:
        return False
    return macd > signal_line if row.get("signal") == "BUY" else (
        macd < signal_line if row.get("signal") == "SELL" else False
    )


def _bollinger_position_pass(row: dict[str, Any]) -> bool:
    price = _diagnostic(row, "price")
    middle = _diagnostic(row, "bollinger_middle")
    upper = _diagnostic(row, "bollinger_upper")
    lower = _diagnostic(row, "bollinger_lower")
    if None in (price, middle, upper, lower):
        return False
    return middle <= price <= upper if row.get("signal") == "BUY" else (
        lower <= price <= middle if row.get("signal") == "SELL" else False
    )


def _candidate_rules() -> list[tuple[str, str, Callable[[dict[str, Any]], bool]]]:
    """Predeclared 2^3 ablation matrix over the three added indicators.

    Every candidate starts from the same already-qualified four-component
    baseline records. Added indicators only filter those baseline signals;
    they do not create new signals or alter the baseline strategy.
    """
    adx = lambda row: (
        _diagnostic(row, "adx14") is not None
        and _diagnostic(row, "adx14") >= 20.0
    )
    macd = _directional_macd_pass
    bollinger = _bollinger_position_pass
    return [
        ("A_BASELINE_4", "Unfiltered original four-component baseline.", lambda row: True),
        ("B_BASELINE_PLUS_ADX", "Original baseline filtered by ADX14 >= 20.", adx),
        ("C_BASELINE_PLUS_MACD", "Original baseline filtered by direction-aligned MACD (12,26,9).", macd),
        ("D_BASELINE_PLUS_BOLLINGER", "Original baseline filtered by directional Bollinger position (20,2).", bollinger),
        ("E_BASELINE_PLUS_ADX_MACD", "Original baseline filtered by ADX14 and direction-aligned MACD.", lambda row: adx(row) and macd(row)),
        ("F_BASELINE_PLUS_ADX_BOLLINGER", "Original baseline filtered by ADX14 and directional Bollinger position.", lambda row: adx(row) and bollinger(row)),
        ("G_BASELINE_PLUS_MACD_BOLLINGER", "Original baseline filtered by direction-aligned MACD and directional Bollinger position.", lambda row: macd(row) and bollinger(row)),
        ("H_BASELINE_PLUS_ALL_3", "Original baseline filtered by ADX14, MACD and Bollinger Bands.", lambda row: adx(row) and macd(row) and bollinger(row)),
    ]

class StrategyExperimentEngine:
    """Compare fixed research hypotheses without modifying signal generation."""

    def __init__(
        self,
        train_fraction: float = 0.60,
        minimum_decisive: int = 30,
        expiry_seconds: int = 60,
    ):
        if not 0.50 <= train_fraction <= 0.80:
            raise ValueError("train_fraction must be between 0.50 and 0.80.")
        if minimum_decisive < 1:
            raise ValueError("minimum_decisive must be positive.")
        if expiry_seconds <= 0:
            raise ValueError("expiry_seconds must be positive.")
        self.train_fraction = train_fraction
        self.minimum_decisive = minimum_decisive
        self.expiry_seconds = expiry_seconds

    def generate(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        valid, overlap_excluded = _sort_and_deduplicate(
            list(records), self.expiry_seconds
        )
        if len(valid) < 2:
            split_index = 0
        else:
            split_index = int(len(valid) * self.train_fraction)
            split_index = min(max(split_index, 1), len(valid) - 1)

        train = valid[:split_index]
        # Purge a full expiry interval around the split. The timestamps are
        # already de-overlapped; this explicit purge documents the boundary.
        boundary = (
            int(valid[split_index]["signal_time"])
            if split_index < len(valid) else None
        )
        train_end = int(train[-1]["signal_time"]) if train else None
        purged_train = (
            train_end is not None and boundary is not None
            and boundary < train_end + self.expiry_seconds
        )
        test = valid[split_index:]
        train_diagnostics = [row for row in train if _has_diagnostics(row)]
        test_diagnostics = [row for row in test if _has_diagnostics(row)]

        experiments = []
        candidates = _candidate_rules()
        for name, description, rule in candidates:
            train_selected = [row for row in train_diagnostics if rule(row)]
            test_selected = [row for row in test_diagnostics if rule(row)]
            baseline_train = _stats(train_diagnostics)
            baseline_test = _stats(test_diagnostics)
            candidate_train = _stats(train_selected)
            candidate_test = _stats(test_selected)
            sufficient = (
                baseline_test["decisive"] >= self.minimum_decisive
                and candidate_test["decisive"] >= self.minimum_decisive
            )
            baseline_rate = baseline_test["win_rate_percent"]
            candidate_rate = candidate_test["win_rate_percent"]
            delta = (
                round(candidate_rate - baseline_rate, 2)
                if sufficient and baseline_rate is not None and candidate_rate is not None
                else None
            )
            experiments.append({
                "name": name,
                "description": description,
                "training": {
                    "baseline": baseline_train,
                    "candidate": candidate_train,
                    "win_rate_delta_percentage_points": (
                        round(
                            candidate_train["win_rate_percent"] - baseline_train["win_rate_percent"],
                            2,
                        )
                        if baseline_train["win_rate_percent"] is not None
                        and candidate_train["win_rate_percent"] is not None else None
                    ),
                },
                "later_segment": {
                    "baseline": baseline_test,
                    "candidate": candidate_test,
                    "win_rate_delta_percentage_points": delta,
                    "minimum_sample_met": sufficient,
                    "status": (
                        "DESCRIPTIVE_RESULT_ONLY"
                        if sufficient else "INSUFFICIENT_DECISIVE_SAMPLE"
                    ),
                },
                "candidate_excluded_from_later_segment": (
                    len(test_diagnostics) - len(test_selected)
                ),
                "signal_retention_percent": (
                    round(100 * len(test_selected) / len(test_diagnostics), 2)
                    if test_diagnostics else None
                ),
                "adoption": "NOT_ALLOWED_BY_THIS_REPORT",
            })

        return {
            "application": "SPECTRA-AI",
            "report_type": "STRATEGY_EXPERIMENT_SCREEN",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "research_only": True,
            "trading_enabled": False,
            "baseline_strategy_modified": False,
            "experiment_execution": "POST_BACKTEST_DIAGNOSTIC_ONLY",
            "dataset_scope_warning": (
                "The later segment is chronological, but candidate hypotheses were informed by "
                "exploratory analysis of this dataset. It is not an independent untouched holdout. "
                "Treat all deltas as screening evidence only; confirm on a newly collected future "
                "dataset before adopting any filter."
            ),
            "method": {
                "ordering": "signal_time_ascending",
                "train_fraction": self.train_fraction,
                "split_index": split_index,
                "training_records": len(train),
                "later_segment_records": len(test),
                "overlapping_or_duplicate_signals_excluded": overlap_excluded,
                "diagnostic_records_training": len(train_diagnostics),
                "diagnostic_records_later_segment": len(test_diagnostics),
                "expiry_seconds": self.expiry_seconds,
                "minimum_decisive_per_comparison": self.minimum_decisive,
                "purge_boundary_overlap_detected": purged_train,
                "pushes_excluded_from_win_rate": True,
                "missing_diagnostics_excluded_from_comparisons": True,
            "ablation_design": "ALL_EIGHT_VARIANTS_FILTER_THE_SAME_ORIGINAL_FOUR_COMPONENT_SIGNAL_RECORDS",
            "added_indicator_hypotheses": {
                "ADX14": "ADX >= 20",
                "MACD": "MACD line above signal for BUY; below signal for SELL",
                "Bollinger_20_2": "BUY price between middle and upper band; SELL price between lower and middle band",
            },
            "baseline_variant_included": True,
            },
            "baseline": {
                "training": _stats(train_diagnostics),
                "later_segment": _stats(test_diagnostics),
                "all_non_overlapping_records": _stats(valid),
            },
            "experiments": experiments,
            "variant_count_including_baseline": len(experiments),
            "decision": (
                "NO_FILTER_ADOPTED. Run the fixed experiments on a newly collected, "
                "chronologically later dataset before considering a strategy change."
            ),
        }

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable


class PerformanceAnalyzer:
    """
    Analyses historical backtest records.

    Research only:
    - Does not predict future profitability.
    - Does not execute trades.
    - Excludes unavailable outcomes from win-rate calculations.
    """

    VALID_RESULTS = {"WIN", "LOSS", "PUSH", "UNAVAILABLE"}

    def __init__(self, records: Iterable[dict[str, Any]]):
        self.records = list(records)

    @staticmethod
    def _value(record, *keys, default=None):
        for key in keys:
            if key in record and record[key] is not None:
                return record[key]
        return default

    @staticmethod
    def _number(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _normalize(self, record):
        result = str(
            self._value(
                record,
                "result",
                "outcome",
                "status",
                default="UNAVAILABLE",
            )
        ).upper()

        if result not in self.VALID_RESULTS:
            result = "UNAVAILABLE"

        score = self._number(
            self._value(record, "score", "signal_score")
        )

        rsi = self._number(
            self._value(record, "rsi", "RSI")
        )

        return {
            "market": str(
                self._value(record, "market", "venue", default="UNKNOWN")
            ).upper(),
            "symbol": str(
                self._value(record, "symbol", "asset", default="UNKNOWN")
            ).upper(),
            "timeframe": str(
                self._value(record, "timeframe", "interval", default="UNKNOWN")
            ),
            "expiration": str(
                self._value(
                    record,
                    "expiration",
                    "expiry",
                    "expiry_duration",
                    default="UNKNOWN",
                )
            ),
            "signal": str(
                self._value(record, "signal", "direction", default="UNKNOWN")
            ).upper(),
            "result": result,
            "score": score,
            "rsi": rsi,
        }

    @staticmethod
    def _calculate_stats(records):
        counts = {
            "WIN": 0,
            "LOSS": 0,
            "PUSH": 0,
            "UNAVAILABLE": 0,
        }

        for record in records:
            counts[record["result"]] += 1

        decisive = counts["WIN"] + counts["LOSS"]

        win_rate = (
            round(counts["WIN"] / decisive * 100, 2)
            if decisive
            else None
        )

        return {
            "total": len(records),
            "wins": counts["WIN"],
            "losses": counts["LOSS"],
            "pushes": counts["PUSH"],
            "unavailable": counts["UNAVAILABLE"],
            "decisive_trades": decisive,
            "win_rate_percent": win_rate,
        }

    def _group_report(self, records, field):
        groups = defaultdict(list)

        for record in records:
            groups[record[field]].append(record)

        return {
            name: self._calculate_stats(group)
            for name, group in sorted(groups.items())
        }

    def _range_report(self, records, field, ranges):
        report = {}

        for label, lower, upper in ranges:
            selected = []

            for record in records:
                value = record[field]

                if value is not None and lower <= value < upper:
                    selected.append(record)

            report[label] = self._calculate_stats(selected)

        return report

    def generate_report(self):
        records = [self._normalize(r) for r in self.records]

        if not records:
            return {
                "status": "NO_DATA",
                "message": "No backtest records were supplied.",
                "total_records": 0,
            }

        return {
            "status": "COMPLETE",
            "generated_at": datetime.now(
                timezone.utc
            ).isoformat(),

            "summary": self._calculate_stats(records),

            "by_market": self._group_report(records, "market"),
            "by_symbol": self._group_report(records, "symbol"),
            "by_timeframe": self._group_report(records, "timeframe"),
            "by_expiration": self._group_report(records, "expiration"),
            "by_signal": self._group_report(records, "signal"),

            "by_score_range": self._range_report(
                records,
                "score",
                [
                    ("0-59", 0, 60),
                    ("60-69", 60, 70),
                    ("70-79", 70, 80),
                    ("80-89", 80, 90),
                    ("90-100", 90, 101),
                ],
            ),

            "by_rsi_range": self._range_report(
                records,
                "rsi",
                [
                    ("Below 30", 0, 30),
                    ("30-40", 30, 40),
                    ("40-50", 40, 50),
                    ("50-60", 50, 60),
                    ("60-70", 60, 70),
                    ("Above 70", 70, 101),
                ],
            ),

            "research_warning": (
                "Historical backtest results do not guarantee future "
                "performance. Results may exclude payout differences, "
                "execution delays, data errors and platform settlement rules."
            ),
        }

    @staticmethod
    def print_report(report):
        print("\n========== SPECTRA-AI PERFORMANCE REPORT ==========")

        if report.get("status") != "COMPLETE":
            print(report.get("message", "No report available."))
            return

        summary = report["summary"]

        print(f"Total records: {summary['total']}")
        print(f"Wins: {summary['wins']}")
        print(f"Losses: {summary['losses']}")
        print(f"Pushes: {summary['pushes']}")
        print(f"Unavailable: {summary['unavailable']}")

        win_rate = summary["win_rate_percent"]

        if win_rate is None:
            print("Win rate: Not available")
        else:
            print(f"Win rate: {win_rate}%")

        for section in (
            "by_market",
            "by_symbol",
            "by_timeframe",
            "by_expiration",
        ):
            print(f"\n--- {section.upper()} ---")

            for name, stats in report[section].items():
                rate = stats["win_rate_percent"]
                rate_text = f"{rate}%" if rate is not None else "N/A"

                print(
                    f"{name}: "
                    f"{stats['wins']} wins / "
                    f"{stats['losses']} losses | "
                    f"Win rate: {rate_text}"
                )

        print("\n===================================================")
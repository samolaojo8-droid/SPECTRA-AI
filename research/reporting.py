from __future__ import annotations

import csv
import io
import json
import os
import tempfile

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from research.performance_analyzer import PerformanceAnalyzer
from research.validation import ResearchValidator


class ResearchReporter:
    """Generate reproducible SPECTRA-AI research reports."""

    def __init__(self, output_dir: str = "research/reports", minimum_trades: int = 100):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.validator = ResearchValidator(minimum_trades=minimum_trades)

    @staticmethod
    def _safe_filename(value: str) -> str:
        cleaned = "".join(char if char.isalnum() or char in "-_" else "_" for char in value)
        return cleaned.strip("_") or "research"

    @staticmethod
    def _atomic_write(path: Path, content: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)
            os.replace(temporary_path, path)
        except Exception:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
            raise

    @staticmethod
    def _unique_signal_counts(records: list[dict[str, Any]]) -> dict[str, int]:
        grouped: dict[str, set[tuple[str, str]]] = {}
        for record in records:
            expiration = str(record.get("expiration", "UNKNOWN"))
            signal_time = record.get("signal_time")
            signal = str(record.get("signal", "UNKNOWN"))
            if signal_time is not None:
                grouped.setdefault(expiration, set()).add((str(signal_time), signal))
        return {key: len(value) for key, value in sorted(grouped.items())}

    def generate(
        self,
        records: Iterable[dict[str, Any]],
        experiment_name: str = "spectra_research",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        records = list(records)
        performance = PerformanceAnalyzer(records).generate_report()
        validation_by_expiration = self.validator.validate_by_expiration(performance)
        aggregate_notice = self.validator.aggregate_validation_notice()
        unique_signal_counts = self._unique_signal_counts(records)

        # A single-expiration experiment can be validated directly. Keep the
        # cross-expiration aggregate explicitly unvalidated when multiple
        # expirations are present, because those outcomes may share signals.
        if len(validation_by_expiration) == 1:
            only_expiration = next(iter(validation_by_expiration))
            single_expiration_validation = dict(validation_by_expiration[only_expiration])
            validation = {
                **single_expiration_validation,
                "expiration": only_expiration,
                "by_expiration": validation_by_expiration,
                "unique_signal_events_by_expiration": unique_signal_counts,
                "warnings": single_expiration_validation["warnings"] + [
                    "Wilson intervals assume independent Bernoulli observations; consecutive signal events may also be temporally dependent."
                ],
            }
        else:
            validation = {
                **aggregate_notice,
                "by_expiration": validation_by_expiration,
                "unique_signal_events_by_expiration": unique_signal_counts,
                "warnings": aggregate_notice["warnings"] + [
                    "Wilson intervals assume independent Bernoulli observations; consecutive signal events may also be temporally dependent."
                ],
            }

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        filename = self._safe_filename(experiment_name)
        report_id = f"{filename}_{timestamp}"
        report = {
            "report_id": report_id,
            "application": "SPECTRA-AI",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "experiment": experiment_name,
            "metadata": metadata or {},
            "performance": performance,
            "validation": validation,
            "records": records,
        }

        json_path = self.output_dir / f"{report_id}.json"
        csv_path = self.output_dir / f"{report_id}.csv"
        self._atomic_write(json_path, json.dumps(report, indent=2, ensure_ascii=False, default=str))

        if records:
            fieldnames = sorted({key for record in records for key in record.keys()})
            buffer = io.StringIO()
            writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(records)
            self._atomic_write(csv_path, buffer.getvalue())
        else:
            self._atomic_write(csv_path, "")

        return {
            "status": "SUCCESS",
            "report_id": report_id,
            "json_file": str(json_path),
            "csv_file": str(csv_path),
            "total_records": len(records),
            "performance": performance,
            "validation": validation,
        }

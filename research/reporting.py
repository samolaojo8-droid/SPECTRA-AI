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
    """
    Generates SPECTRA-AI research reports.

    Outputs:
    - JSON performance report
    - CSV backtest records
    - Statistical validation
    """

    def __init__(
        self,
        output_dir: str = "research/reports",
        minimum_trades: int = 100,
    ):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.validator = ResearchValidator(
            minimum_trades=minimum_trades
        )

    @staticmethod
    def _safe_filename(value: str) -> str:
        cleaned = "".join(
            char if char.isalnum() or char in "-_" else "_"
            for char in value
        )
        return cleaned.strip("_") or "research"

    @staticmethod
    def _atomic_write(path: Path, content: str):
        path.parent.mkdir(parents=True, exist_ok=True)

        fd, temporary_path = tempfile.mkstemp(
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
        )

        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(content)

            os.replace(temporary_path, path)

        except Exception:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
            raise

    def generate(
        self,
        records: Iterable[dict[str, Any]],
        experiment_name: str = "spectra_research",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:

        records = list(records)

        analyzer = PerformanceAnalyzer(records)
        performance = analyzer.generate_report()

        validation = self.validator.validate(performance)

        timestamp = datetime.now(timezone.utc).strftime(
            "%Y%m%d_%H%M%S_%f"
        )

        filename = self._safe_filename(experiment_name)
        report_id = f"{filename}_{timestamp}"

        report = {
            "report_id": report_id,
            "application": "SPECTRA-AI",
            "generated_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "experiment": experiment_name,
            "metadata": metadata or {},
            "performance": performance,
            "validation": validation,
            "records": records,
        }

        json_path = self.output_dir / f"{report_id}.json"
        csv_path = self.output_dir / f"{report_id}.csv"

        json_content = json.dumps(
            report,
            indent=2,
            ensure_ascii=False,
            default=str,
        )

        self._atomic_write(json_path, json_content)

        if records:
            fieldnames = sorted({
                key
                for record in records
                for key in record.keys()
            })

            buffer = io.StringIO()

            writer = csv.DictWriter(
                buffer,
                fieldnames=fieldnames,
                extrasaction="ignore",
            )

            writer.writeheader()
            writer.writerows(records)

            self._atomic_write(
                csv_path,
                buffer.getvalue(),
            )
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
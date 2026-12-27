import csv
import json

from research.performance_analyzer import PerformanceAnalyzer
from research.reporting import ResearchReporter


def sample_records():
    return [
        {
            "market": "NORMAL",
            "symbol": "EURUSD",
            "timeframe": "1m",
            "expiration": "1m",
            "signal": "BUY",
            "score": 85,
            "rsi": 55,
            "result": "WIN",
        },
        {
            "market": "NORMAL",
            "symbol": "EURUSD",
            "timeframe": "1m",
            "expiration": "1m",
            "signal": "SELL",
            "score": 82,
            "rsi": 42,
            "result": "LOSS",
        },
        {
            "market": "OTC",
            "symbol": "GBPUSD",
            "timeframe": "1m",
            "expiration": "1m",
            "signal": "BUY",
            "score": 91,
            "rsi": 60,
            "result": "WIN",
        },
        {
            "market": "OTC",
            "symbol": "GBPUSD",
            "timeframe": "1m",
            "expiration": "1m",
            "signal": "WAIT",
            "score": 50,
            "rsi": 50,
            "result": "UNAVAILABLE",
        },
    ]


def test_performance_summary():
    analyzer = PerformanceAnalyzer(sample_records())
    report = analyzer.generate_report()

    summary = report["summary"]

    assert report["status"] == "COMPLETE"
    assert summary["total"] == 4
    assert summary["wins"] == 2
    assert summary["losses"] == 1
    assert summary["unavailable"] == 1

    # Unavailable outcomes are excluded from the win-rate denominator.
    assert summary["win_rate_percent"] == 66.67


def test_market_grouping():
    analyzer = PerformanceAnalyzer(sample_records())
    report = analyzer.generate_report()

    assert "NORMAL" in report["by_market"]
    assert "OTC" in report["by_market"]

    assert report["by_market"]["NORMAL"]["wins"] == 1
    assert report["by_market"]["OTC"]["wins"] == 1


def test_symbol_grouping():
    analyzer = PerformanceAnalyzer(sample_records())
    report = analyzer.generate_report()

    assert report["by_symbol"]["EURUSD"]["total"] == 2
    assert report["by_symbol"]["GBPUSD"]["total"] == 2


def test_score_ranges():
    analyzer = PerformanceAnalyzer(sample_records())
    report = analyzer.generate_report()

    assert report["by_score_range"]["80-89"]["total"] == 2
    assert report["by_score_range"]["90-100"]["total"] == 1


def test_empty_records():
    analyzer = PerformanceAnalyzer([])
    report = analyzer.generate_report()

    assert report["status"] == "NO_DATA"
    assert report["total_records"] == 0


def test_report_generation(tmp_path):
    reporter = ResearchReporter(output_dir=str(tmp_path))

    result = reporter.generate(
        records=sample_records(),
        experiment_name="test_experiment",
        metadata={"purpose": "automated test"},
    )

    assert result["status"] == "SUCCESS"
    assert result["total_records"] == 4

    json_path = tmp_path / f"{result['report_id']}.json"
    csv_path = tmp_path / f"{result['report_id']}.csv"

    assert json_path.exists()
    assert csv_path.exists()

    with open(json_path, encoding="utf-8") as file:
        saved_report = json.load(file)

    assert saved_report["experiment"] == "test_experiment"
    assert len(saved_report["records"]) == 4


def test_csv_contains_backtest_records(tmp_path):
    reporter = ResearchReporter(output_dir=str(tmp_path))

    result = reporter.generate(sample_records())

    csv_path = tmp_path / f"{result['report_id']}.csv"

    with open(csv_path, encoding="utf-8") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 4
    assert rows[0]["symbol"] == "EURUSD"


def test_empty_report_generation(tmp_path):
    reporter = ResearchReporter(output_dir=str(tmp_path))

    result = reporter.generate([])

    assert result["status"] == "SUCCESS"
    assert result["total_records"] == 0
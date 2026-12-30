import csv
import json

from research.performance_analyzer import PerformanceAnalyzer
from research.reporting import ResearchReporter


def sample_records():
    return [
        {"market": "NORMAL", "symbol": "EURUSD", "timeframe": "1m", "expiration": "1m", "signal": "BUY", "score": 85, "rsi": 55, "signal_time": 100, "result": "WIN"},
        {"market": "NORMAL", "symbol": "EURUSD", "timeframe": "1m", "expiration": "1m", "signal": "SELL", "score": 82, "rsi": 42, "signal_time": 160, "result": "LOSS"},
        {"market": "OTC", "symbol": "GBPUSD", "timeframe": "1m", "expiration": "2m", "signal": "BUY", "score": 91, "rsi": 60, "signal_time": 100, "result": "WIN"},
        {"market": "OTC", "symbol": "GBPUSD", "timeframe": "1m", "expiration": "30s", "signal": "WAIT", "score": 50, "rsi": 50, "signal_time": 100, "result": "UNAVAILABLE"},
    ]


def test_performance_summary():
    report = PerformanceAnalyzer(sample_records()).generate_report()
    assert report["status"] == "COMPLETE"
    assert report["summary"]["total"] == 4
    assert report["summary"]["wins"] == 2
    assert report["summary"]["losses"] == 1
    assert report["summary"]["unavailable"] == 1
    assert report["summary"]["win_rate_percent"] == 66.67


def test_market_symbol_and_score_grouping():
    report = PerformanceAnalyzer(sample_records()).generate_report()
    assert set(report["by_market"]) == {"NORMAL", "OTC"}
    assert report["by_market"]["NORMAL"]["wins"] == 1
    assert report["by_symbol"]["EURUSD"]["total"] == 2
    assert report["by_symbol"]["GBPUSD"]["total"] == 2
    assert report["by_score_range"]["80-89"]["total"] == 2


def test_empty_records():
    report = PerformanceAnalyzer([]).generate_report()
    assert report["status"] == "NO_DATA"


def test_report_generation_and_expiry_validation(tmp_path):
    result = ResearchReporter(output_dir=str(tmp_path)).generate(
        sample_records(), experiment_name="test_experiment",
        metadata={"purpose": "automated test"},
    )
    assert result["status"] == "SUCCESS"
    validation = result["validation"]
    assert validation["status"] == "NOT_APPLICABLE_CROSS_EXPIRY"
    assert validation["sample_size"] is None
    assert validation["by_expiration"]["1m"]["sample_size"] == 2
    assert validation["by_expiration"]["2m"]["sample_size"] == 1
    assert validation["by_expiration"]["30s"]["sample_size"] == 0
    assert validation["unique_signal_events_by_expiration"]["1m"] == 2

    json_path = tmp_path / f"{result['report_id']}.json"
    csv_path = tmp_path / f"{result['report_id']}.csv"
    assert json_path.exists() and csv_path.exists()
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(saved["records"]) == 4
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(rows) == 4


def test_single_expiration_report_uses_its_own_validation(tmp_path):
    records = [
        {"market": "NORMAL", "symbol": "EURUSD", "timeframe": "1m", "expiration": "1m", "signal": "BUY", "score": 100, "signal_time": index * 60, "result": "WIN" if index < 60 else "LOSS"}
        for index in range(100)
    ]

    result = ResearchReporter(output_dir=str(tmp_path), minimum_trades=100).generate(
        records, experiment_name="single_expiration",
    )

    validation = result["validation"]
    assert validation["status"] == "SAMPLE_SIZE_MET"
    assert validation["expiration"] == "1m"
    assert validation["sample_size"] == 100
    assert validation["win_rate_percent"] == 60.0
    assert validation["by_expiration"]["1m"]["status"] == "SAMPLE_SIZE_MET"


def test_empty_report_generation(tmp_path):
    result = ResearchReporter(output_dir=str(tmp_path)).generate([])
    assert result["status"] == "SUCCESS"
    assert result["total_records"] == 0
    assert result["validation"]["status"] == "NOT_APPLICABLE_CROSS_EXPIRY"

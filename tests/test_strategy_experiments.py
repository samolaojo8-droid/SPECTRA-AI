import pytest

from research.strategy_experiments import StrategyExperimentEngine


def make_records(count=100):
    rows = []
    for index in range(count):
        signal = "SELL" if index % 2 else "BUY"
        rsi = 38.0 if signal == "SELL" and index % 4 == 1 else 55.0
        result = "WIN" if index % 3 else "LOSS"
        rows.append({
            "signal_time": 1_700_000_000 + index * 60,
            "signal": signal,
            "result": result,
            "status": "EVALUATED",
            "diagnostics": {
                "available": True,
                "rsi14": rsi,
                "price_distance_from_ema20_atr": 0.5 if index % 5 else 1.2,
                "regime": "TRENDING_UP" if signal == "BUY" else "TRENDING_DOWN",
                "price": 1.0,
                "adx14": 25.0 if index % 3 else 15.0,
                "macd": 0.2 if signal == "BUY" else -0.2,
                "macd_signal": 0.1 if signal == "BUY" else -0.1,
                "bollinger_lower": 0.8,
                "bollinger_middle": 1.0,
                "bollinger_upper": 1.2,
            },
        })
    return rows


def test_experiment_report_is_chronological_and_research_only():
    report = StrategyExperimentEngine(minimum_decisive=5).generate(make_records())

    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["baseline_strategy_modified"] is False
    assert report["method"]["training_records"] == 60
    assert report["method"]["later_segment_records"] == 40
    assert len(report["experiments"]) == 8
    assert report["method"]["baseline_variant_included"] is True
    assert report["experiments"][0]["name"] == "A_BASELINE_4"
    assert report["experiments"][-1]["name"] == "H_BASELINE_PLUS_ALL_3"
    assert all(item["adoption"] == "NOT_ALLOWED_BY_THIS_REPORT" for item in report["experiments"])


def test_duplicate_and_overlapping_signal_times_are_excluded():
    records = make_records(10)
    duplicate = dict(records[2])
    records.append(duplicate)
    overlapping = dict(records[3])
    overlapping["signal_time"] = records[2]["signal_time"] + 30
    records.append(overlapping)

    report = StrategyExperimentEngine(minimum_decisive=1).generate(records)

    assert report["method"]["overlapping_or_duplicate_signals_excluded"] >= 2


def test_pushes_are_not_counted_as_decisive():
    records = make_records(20)
    for row in records:
        row["result"] = "PUSH"

    report = StrategyExperimentEngine(minimum_decisive=1).generate(records)

    assert report["baseline"]["all_non_overlapping_records"]["pushes"] == 20
    assert report["baseline"]["all_non_overlapping_records"]["decisive"] == 0
    assert report["baseline"]["all_non_overlapping_records"]["win_rate_percent"] is None


def test_missing_diagnostics_are_not_used_in_candidate_comparisons():
    records = make_records(20)
    records[0]["diagnostics"] = {"available": False}

    report = StrategyExperimentEngine(minimum_decisive=1).generate(records)

    assert report["method"]["diagnostic_records_training"] + report["method"]["diagnostic_records_later_segment"] == 19


def test_invalid_configuration_is_rejected():
    with pytest.raises(ValueError):
        StrategyExperimentEngine(train_fraction=0.9)
    with pytest.raises(ValueError):
        StrategyExperimentEngine(minimum_decisive=0)
    with pytest.raises(ValueError):
        StrategyExperimentEngine(expiry_seconds=0)


def test_candidate_filters_do_not_claim_to_prove_causation_or_adoption():
    report = StrategyExperimentEngine(minimum_decisive=1).generate(make_records())
    assert "not an independent untouched holdout" in report["dataset_scope_warning"]
    assert "NO_FILTER_ADOPTED" in report["decision"]

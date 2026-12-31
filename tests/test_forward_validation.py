import pytest

from research.forward_validation import ForwardValidationEngine


def records(count=120):
    output = []
    for index in range(count):
        signal = "SELL" if index % 2 else "BUY"
        output.append({
            "signal_time": 1_800_000_000 + index * 60,
            "signal": signal,
            "status": "EVALUATED",
            "result": "WIN" if index % 3 else "LOSS",
            "diagnostics": {
                "available": True,
                "rsi14": 38.0 if signal == "SELL" and index % 4 == 1 else 55.0,
                "price_distance_from_ema20_atr": 0.5 if index % 5 else 1.2,
                "regime": "TRENDING_UP" if signal == "BUY" else "TRENDING_DOWN",
            },
        })
    return output


def run_engine(rows, minimum=20):
    return ForwardValidationEngine(
        minimum_decisive=minimum,
        expiry_seconds=60,
    ).generate(
        rows,
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
        dataset_sha256="test-hash",
        forward_start_time=1_800_000_000,
        forward_end_time=1_800_000_000 + 10_000,
        warmup_candles=120,
        forward_candles=len(rows),
    )


def test_forward_report_uses_only_future_window_and_keeps_baseline_unchanged():
    rows = records(120)
    historical = dict(rows[0])
    historical["signal_time"] = 1_799_999_000
    report = run_engine([historical] + rows)

    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False
    assert report["baseline_strategy_modified"] is False
    assert report["baseline"]["records"] == 120
    assert len(report["experiments"]) == 4


def test_forward_filters_are_not_adopted_automatically():
    report = run_engine(records())
    assert all(item["adoption"] == "NOT_AUTOMATICALLY_APPROVED" for item in report["experiments"])
    assert "NO_FILTER_ADOPTED" in report["decision"]


def test_overlapping_and_duplicate_signals_are_excluded():
    rows = records(10)
    duplicate = dict(rows[2])
    overlap = dict(rows[3])
    overlap["signal_time"] = rows[2]["signal_time"] + 30

    report = run_engine(rows + [duplicate, overlap], minimum=1)

    assert report["method"]["overlapping_or_duplicate_signals_excluded"] == 2


def test_pushes_are_counted_but_not_decisive():
    rows = records(10)
    for row in rows:
        row["result"] = "PUSH"

    report = run_engine(rows, minimum=1)

    assert report["baseline"]["pushes"] == 10
    assert report["baseline"]["decisive"] == 0
    assert report["baseline"]["win_rate_percent"] is None


def test_missing_diagnostics_are_excluded_only_from_filter_comparisons():
    rows = records(20)
    rows[0]["diagnostics"] = {"available": False}

    report = run_engine(rows, minimum=1)

    assert report["baseline"]["records"] == 20
    assert report["matched_baseline_for_filter_comparisons"]["records"] == 19


def test_small_sample_is_not_promoted_to_forward_result():
    report = run_engine(records(20), minimum=100)

    assert all(item["status"] == "INSUFFICIENT_DECISIVE_SAMPLE" for item in report["experiments"])


def test_preliminary_sample_does_not_claim_full_validation():
    report = run_engine(records(80), minimum=20)

    assert report["method"]["preliminary_minimum_decisive_per_comparison"] == 20
    assert report["method"]["full_validation_minimum_decisive_per_comparison"] == 100
    assert report["evidence_level"] == "PRELIMINARY_ONLY_MORE_FUTURE_OBSERVATIONS_REQUIRED"
    assert all(item["full_validation_sample_met"] is False for item in report["experiments"])


def test_payout_reference_is_not_misrepresented_as_actual_payout():
    report = run_engine(records())

    assert report["payout_reference_only"]["actual_payout_used"] is None
    assert report["payout_reference_only"]["break_even_win_rate_percent"]["90_percent_payout"] == 52.63


@pytest.mark.parametrize("kwargs", [
    {"minimum_decisive": 0},
    {"expiry_seconds": 0},
    {"minimum_decisive": 101},
])
def test_invalid_engine_configuration_is_rejected(kwargs):
    with pytest.raises(ValueError):
        ForwardValidationEngine(**kwargs)



def test_seven_component_candidate_is_reported_separately_and_never_adopted():
    rows = records(40)
    report = ForwardValidationEngine(
        minimum_decisive=10,
        full_validation_minimum=100,
        expiry_seconds=60,
    ).generate(
        rows,
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
        dataset_sha256="candidate-hash",
        forward_start_time=1_800_000_000,
        forward_end_time=1_800_000_000 + 10_000,
        warmup_candles=120,
        forward_candles=41,
        candidate_records=rows[:15],
    )
    candidate = report["seven_component_candidate"]
    assert candidate["research_only"] is True
    assert candidate["production_enabled"] is False
    assert candidate["adoption"] == "NOT_APPROVED"
    assert candidate["statistics"]["records"] == 15
    assert candidate["minimum_sample_met"] is True
    assert candidate["full_validation_sample_met"] is False

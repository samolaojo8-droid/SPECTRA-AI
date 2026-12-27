import pytest

from research.validation import ResearchValidator


def make_performance(
    wins=60,
    losses=40,
    pushes=0,
    unavailable=0,
):
    decisive = wins + losses

    return {
        "summary": {
            "total": decisive + pushes + unavailable,
            "wins": wins,
            "losses": losses,
            "pushes": pushes,
            "unavailable": unavailable,
            "decisive_trades": decisive,
        }
    }


def test_wilson_interval():
    result = ResearchValidator.wilson_interval(60, 40)

    assert result["lower_percent"] is not None
    assert result["upper_percent"] is not None
    assert result["lower_percent"] < 60
    assert result["upper_percent"] > 60


def test_wilson_interval_without_trades():
    result = ResearchValidator.wilson_interval(0, 0)

    assert result["lower_percent"] is None
    assert result["upper_percent"] is None


def test_minimum_sample_requirement():
    validator = ResearchValidator(minimum_trades=100)

    result = validator.validate(
        make_performance(wins=30, losses=20)
    )

    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["sample_size"] == 50
    assert result["checks"]["minimum_sample"] is False


def test_sufficient_sample_size():
    validator = ResearchValidator(minimum_trades=100)

    result = validator.validate(
        make_performance(wins=60, losses=40)
    )

    assert result["status"] == "SAMPLE_SIZE_MET"
    assert result["sample_size"] == 100
    assert result["checks"]["minimum_sample"] is True


def test_unavailable_outcomes_are_excluded():
    validator = ResearchValidator(minimum_trades=100)

    result = validator.validate(
        make_performance(
            wins=60,
            losses=40,
            unavailable=25,
        )
    )

    assert result["sample_size"] == 100
    assert result["win_rate_percent"] == 60
    assert any(
        "unavailable" in warning.lower()
        for warning in result["warnings"]
    )


def test_pushes_are_excluded_from_win_rate():
    validator = ResearchValidator(minimum_trades=100)

    result = validator.validate(
        make_performance(
            wins=60,
            losses=40,
            pushes=10,
        )
    )

    assert result["sample_size"] == 100
    assert result["win_rate_percent"] == 60


def test_inconsistent_total_is_rejected():
    validator = ResearchValidator()

    performance = make_performance(wins=60, losses=40)
    performance["summary"]["total"] = 200

    with pytest.raises(ValueError):
        validator.validate(performance)


def test_negative_counts_are_rejected():
    validator = ResearchValidator()

    with pytest.raises(ValueError):
        validator.validate(
            make_performance(wins=-5, losses=10)
        )


def test_invalid_minimum_trades():
    with pytest.raises(ValueError):
        ResearchValidator(minimum_trades=0)


def test_empty_performance():
    validator = ResearchValidator()

    result = validator.validate({})

    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["sample_size"] == 0
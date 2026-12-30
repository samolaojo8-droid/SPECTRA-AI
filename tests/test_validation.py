import pytest

from research.validation import ResearchValidator


def make_performance(wins=60, losses=40, pushes=0, unavailable=0):
    decisive = wins + losses
    return {"summary": {
        "total": decisive + pushes + unavailable,
        "wins": wins, "losses": losses, "pushes": pushes,
        "unavailable": unavailable, "decisive_trades": decisive,
    }}


def test_wilson_interval():
    result = ResearchValidator.wilson_interval(60, 40)
    assert result["lower_percent"] < 60
    assert result["upper_percent"] > 60


def test_wilson_interval_without_trades():
    result = ResearchValidator.wilson_interval(0, 0)
    assert result == {"lower_percent": None, "upper_percent": None}


def test_minimum_sample_requirement():
    result = ResearchValidator(minimum_trades=100).validate(make_performance(30, 20))
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["sample_size"] == 50
    assert result["checks"]["minimum_sample"] is False


def test_sufficient_sample_size():
    result = ResearchValidator(minimum_trades=100).validate(make_performance(60, 40))
    assert result["status"] == "SAMPLE_SIZE_MET"
    assert result["sample_size"] == 100


def test_unavailable_and_pushes_excluded():
    result = ResearchValidator().validate(make_performance(60, 40, pushes=10, unavailable=25))
    assert result["sample_size"] == 100
    assert result["win_rate_percent"] == 60
    assert len(result["warnings"]) == 2


def test_inconsistent_total_is_rejected():
    performance = make_performance()
    performance["summary"]["total"] = 200
    with pytest.raises(ValueError):
        ResearchValidator().validate(performance)


def test_negative_counts_are_rejected():
    with pytest.raises(ValueError):
        ResearchValidator().validate(make_performance(-5, 10))


def test_invalid_minimum_trades():
    with pytest.raises(ValueError):
        ResearchValidator(minimum_trades=0)


def test_empty_performance():
    assert ResearchValidator().validate({})["status"] == "INSUFFICIENT_DATA"


def test_expirations_are_validated_independently():
    validator = ResearchValidator(minimum_trades=100)
    performance = {
        "by_expiration": {
            "1m": {"wins": 60, "losses": 40, "pushes": 0, "unavailable": 0, "total": 100},
            "2m": {"wins": 20, "losses": 30, "pushes": 0, "unavailable": 0, "total": 50},
            "30s": {"wins": 0, "losses": 0, "pushes": 0, "unavailable": 595, "total": 595},
        }
    }
    result = validator.validate_by_expiration(performance)
    assert result["1m"]["status"] == "SAMPLE_SIZE_MET"
    assert result["2m"]["status"] == "INSUFFICIENT_DATA"
    assert result["30s"]["status"] == "INSUFFICIENT_DATA"
    assert result["30s"]["win_rate_percent"] is None


def test_cross_expiration_aggregate_is_never_validated():
    notice = ResearchValidator.aggregate_validation_notice()
    assert notice["status"] == "NOT_APPLICABLE_CROSS_EXPIRY"
    assert notice["sample_size"] is None

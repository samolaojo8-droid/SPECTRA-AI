from datetime import datetime, timedelta, timezone

import pytest

from services.signal_history import SignalHistoryRepository


@pytest.fixture
def repository():
    repo = SignalHistoryRepository("sqlite:///:memory:")
    yield repo
    repo.close()


def sample(**overrides):
    now = datetime.now(timezone.utc)
    values = {
        "chat_id": 12345,
        "symbol": "EURUSD_OTC",
        "market": "OTC",
        "direction": "SELL",
        "timeframe": "1m",
        "expiration": "1m",
        "payout_percent": 92,
        "reference_price": 1.08321,
        "quote_timestamp": now,
        "planned_entry_at": now + timedelta(minutes=1),
        "planned_expiry_at": now + timedelta(minutes=2),
    }
    values.update(overrides)
    return values


def test_records_signal_as_unverified_without_inventing_entry_or_expiry(repository):
    record = repository.record_signal(**sample())

    assert record.outcome == "UNVERIFIED"
    assert record.entry_price is None
    assert record.expiry_price is None
    assert "not been independently verified" in record.verification_note


def test_history_is_isolated_by_chat_and_newest_first(repository):
    first = repository.record_signal(**sample(chat_id="one", symbol="EURUSD"))
    second = repository.record_signal(**sample(chat_id="two", symbol="GBPUSD"))
    third = repository.record_signal(**sample(chat_id="one", symbol="AUDCAD"))

    records = repository.recent(chat_id="one")

    assert [item.symbol for item in records] == ["AUDCAD", "EURUSD"]
    assert all(item.signal_id != second.signal_id for item in records)
    assert {item.signal_id for item in records} == {first.signal_id, third.signal_id}


@pytest.mark.parametrize("market", ["OTHER", "", None])
def test_rejects_invalid_market(repository, market):
    with pytest.raises(ValueError, match="Market must be NORMAL or OTC"):
        repository.record_signal(**sample(market=market))


@pytest.mark.parametrize("direction", ["CALL", "PUT", "WAIT", None])
def test_rejects_noncanonical_direction(repository, direction):
    with pytest.raises(ValueError, match="Direction must be BUY or SELL"):
        repository.record_signal(**sample(direction=direction))


@pytest.mark.parametrize("price", [0, -1, float("nan"), float("inf"), True, "bad"])
def test_rejects_invalid_reference_price(repository, price):
    with pytest.raises(ValueError, match="Reference price"):
        repository.record_signal(**sample(reference_price=price))


def test_rejects_naive_timestamps(repository):
    now = datetime.now()
    with pytest.raises(ValueError, match="timezone-aware"):
        repository.record_signal(**sample(quote_timestamp=now))


def test_rejects_expiry_before_entry(repository):
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="after planned entry"):
        repository.record_signal(
            **sample(planned_entry_at=now + timedelta(minutes=2),
                     planned_expiry_at=now + timedelta(minutes=1))
        )


def test_rejects_invalid_history_limit(repository):
    with pytest.raises(ValueError, match="between 1 and 50"):
        repository.recent(chat_id="one", limit=0)

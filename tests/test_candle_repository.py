from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event

from database.candle_repository import (
    CandleRepository,
    RepositoryError,
)


@pytest.fixture
def repository(tmp_path):
    database_path = tmp_path / "spectra_test.db"

    repo = CandleRepository(
        database_url=f"sqlite:///{database_path}"
    )

    yield repo

    repo.close()


def make_candle(
    symbol="EURUSD",
    market="NORMAL",
    timeframe="1m",
    timestamp=1700000040,
    open_price=1.1000,
    high=1.1050,
    low=1.0950,
    close=1.1020,
    volume=100,
    complete=True,
):
    return {
        "symbol": symbol,
        "market": market,
        "timeframe": timeframe,
        "time": timestamp,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "complete": complete,
    }


def test_repository_initializes(repository):
    assert repository is not None


def test_save_single_candle(repository):
    result = repository.save_candle(make_candle())

    assert result["status"] == "SUCCESS"
    assert repository.count_candles() == 1


def test_duplicate_candle_is_detected(repository):
    candle = make_candle()

    first = repository.save_candle(candle)
    second = repository.save_candle(candle)

    assert first["status"] == "SUCCESS"
    assert second["status"] == "DUPLICATE"
    assert repository.count_candles() == 1


def test_incomplete_candle_is_rejected(repository):
    with pytest.raises(RepositoryError):
        repository.save_candle(make_candle(complete=False))


def test_invalid_market_is_rejected(repository):
    with pytest.raises(RepositoryError):
        repository.save_candle(make_candle(market="UNKNOWN"))


def test_invalid_timeframe_is_rejected(repository):
    with pytest.raises(RepositoryError):
        repository.save_candle(make_candle(timeframe="10m"))


def test_empty_symbol_is_rejected(repository):
    with pytest.raises(RepositoryError):
        repository.save_candle(make_candle(symbol=""))


def test_unaligned_timestamp_is_rejected(repository):
    with pytest.raises(RepositoryError):
        repository.save_candle(make_candle(timestamp=1700000041))


def test_invalid_ohlc_is_rejected(repository):
    candle = make_candle(
        open_price=1.1000,
        high=1.0900,
        low=1.0950,
        close=1.1020,
    )

    with pytest.raises(RepositoryError):
        repository.save_candle(candle)


def test_negative_volume_is_rejected(repository):
    with pytest.raises(RepositoryError):
        repository.save_candle(make_candle(volume=-1))


def test_batch_save(repository):
    candles = [
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
        make_candle(timestamp=1700000160),
    ]

    result = repository.save_candles(candles)

    assert result["status"] == "SUCCESS"
    assert result["saved"] == 3
    assert repository.count_candles() == 3


def test_batch_save_detects_existing_duplicate(repository):
    repository.save_candle(
        make_candle(timestamp=1700000040)
    )

    result = repository.save_candles([
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
    ])

    assert result["saved"] == 1
    assert result["duplicates"] == 1
    assert repository.count_candles() == 2


def test_invalid_batch_does_not_save_partial_data(repository):
    candles = [
        make_candle(timestamp=1700000040),
        make_candle(
            timestamp=1700000100,
            complete=False,
        ),
    ]

    with pytest.raises(RepositoryError):
        repository.save_candles(candles)

    assert repository.count_candles() == 0


def test_retrieval_is_chronological(repository):
    repository.save_candles([
        make_candle(timestamp=1700000160),
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
    ])

    candles = repository.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
    )

    timestamps = [
        candle["time"]
        for candle in candles
    ]

    assert timestamps == sorted(timestamps)


def test_retrieval_filters_symbol(repository):
    repository.save_candles([
        make_candle(
            symbol="EURUSD",
            timestamp=1700000040,
        ),
        make_candle(
            symbol="GBPUSD",
            timestamp=1700000040,
        ),
    ])

    candles = repository.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
    )

    assert len(candles) == 1
    assert candles[0]["symbol"] == "EURUSD"


def test_normal_and_otc_are_separate(repository):
    repository.save_candles([
        make_candle(
            market="NORMAL",
            timestamp=1700000040,
        ),
        make_candle(
            market="OTC",
            timestamp=1700000040,
        ),
    ])

    normal = repository.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
    )

    otc = repository.get_candles(
        symbol="EURUSD",
        market="OTC",
        timeframe="1m",
    )

    assert len(normal) == 1
    assert len(otc) == 1


def test_retrieval_limit(repository):
    repository.save_candles([
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
        make_candle(timestamp=1700000160),
    ])

    candles = repository.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
        limit=2,
    )

    assert len(candles) == 2


def test_start_time_filter(repository):
    repository.save_candles([
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
        make_candle(timestamp=1700000160),
    ])

    candles = repository.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
        start_time=1700000100,
    )

    assert all(
        candle["time"] >= 1700000100
        for candle in candles
    )


def test_end_time_filter(repository):
    repository.save_candles([
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
        make_candle(timestamp=1700000160),
    ])

    candles = repository.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
        end_time=1700000100,
    )

    assert all(
        candle["time"] <= 1700000100
        for candle in candles
    )


def test_count_all_candles(repository):
    repository.save_candles([
        make_candle(timestamp=1700000040),
        make_candle(timestamp=1700000100),
        make_candle(timestamp=1700000160),
    ])

    assert repository.count_candles() == 3


def test_count_by_symbol(repository):
    repository.save_candles([
        make_candle(
            symbol="EURUSD",
            timestamp=1700000040,
        ),
        make_candle(
            symbol="GBPUSD",
            timestamp=1700000040,
        ),
    ])

    assert repository.count_candles(
        symbol="EURUSD"
    ) == 1


def test_count_by_market(repository):
    repository.save_candles([
        make_candle(
            market="NORMAL",
            timestamp=1700000040,
        ),
        make_candle(
            market="OTC",
            timestamp=1700000040,
        ),
    ])

    assert repository.count_candles(
        market="NORMAL"
    ) == 1

    assert repository.count_candles(
        market="OTC"
    ) == 1


def test_delete_by_symbol(repository):
    repository.save_candles([
        make_candle(
            symbol="EURUSD",
            timestamp=1700000040,
        ),
        make_candle(
            symbol="GBPUSD",
            timestamp=1700000040,
        ),
    ])

    repository.delete_candles(symbol="EURUSD")

    assert repository.count_candles() == 1
    assert repository.count_candles(symbol="EURUSD") == 0


def test_delete_by_market(repository):
    repository.save_candles([
        make_candle(
            market="NORMAL",
            timestamp=1700000040,
        ),
        make_candle(
            market="OTC",
            timestamp=1700000040,
        ),
    ])

    repository.delete_candles(market="OTC")

    assert repository.count_candles(market="OTC") == 0
    assert repository.count_candles(market="NORMAL") == 1


def test_database_persistence_after_reopening(tmp_path):
    database_path = tmp_path / "persistent.db"
    database_url = f"sqlite:///{database_path}"

    first = CandleRepository(
        database_url=database_url
    )

    first.save_candle(make_candle())
    first.close()

    second = CandleRepository(
        database_url=database_url
    )

    candles = second.get_candles(
        symbol="EURUSD",
        market="NORMAL",
        timeframe="1m",
    )

    assert len(candles) == 1

    second.close()


def test_concurrent_duplicate_writes_are_handled_safely(tmp_path):
    database_path = tmp_path / "concurrent_test.db"
    database_url = f"sqlite:///{database_path}"

    first_repository = CandleRepository(
        database_url=database_url
    )

    second_repository = CandleRepository(
        database_url=database_url
    )

    barrier = Barrier(2)

    def synchronize_insert_attempts(
        connection,
        cursor,
        statement,
        parameters,
        context,
        executemany,
    ):
        normalized_statement = statement.strip().upper()

        if (
            normalized_statement.startswith("INSERT")
            and "MARKET_CANDLES" in normalized_statement
        ):
            barrier.wait(timeout=10)

    event.listen(
        first_repository.engine,
        "before_cursor_execute",
        synchronize_insert_attempts,
    )

    event.listen(
        second_repository.engine,
        "before_cursor_execute",
        synchronize_insert_attempts,
    )

    candle = make_candle()

    def save(repository):
        return repository.save_candle(candle)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(save, first_repository),
                executor.submit(save, second_repository),
            ]

            results = [
                future.result(timeout=20)
                for future in futures
            ]

        statuses = sorted(
            result["status"]
            for result in results
        )

        assert statuses == [
            "DUPLICATE",
            "SUCCESS",
        ]

    finally:
        event.remove(
            first_repository.engine,
            "before_cursor_execute",
            synchronize_insert_attempts,
        )

        event.remove(
            second_repository.engine,
            "before_cursor_execute",
            synchronize_insert_attempts,
        )

        first_repository.close()
        second_repository.close()

    # Both writers must resolve to exactly one stored candle.
    verification_repository = CandleRepository(
        database_url=database_url
    )

    try:
        assert verification_repository.count_candles() == 1
    finally:
        verification_repository.close()
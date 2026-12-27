import pytest

from database.candle_repository import (
    CandleRepository,
    RepositoryError,
)


@pytest.fixture
def repository(tmp_path):
    database_path = tmp_path / "test_spectra.db"
    database_url = f"sqlite:///{database_path}"

    repo = CandleRepository(database_url=database_url)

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


class TestCandleRepository:

    def test_repository_initializes(self, repository):
        assert repository is not None

    def test_save_valid_candle(self, repository):
        candle = make_candle()

        result = repository.save_candle(candle)

        assert result["status"] == "SUCCESS"

    def test_duplicate_candle_is_not_saved_twice(self, repository):
        candle = make_candle()

        first = repository.save_candle(candle)
        second = repository.save_candle(candle)

        assert first["status"] == "SUCCESS"
        assert second["status"] == "DUPLICATE"

        assert repository.count_candles() == 1

    def test_incomplete_candle_is_rejected(self, repository):
        candle = make_candle(complete=False)

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_invalid_market_is_rejected(self, repository):
        candle = make_candle(market="UNKNOWN")

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_invalid_timeframe_is_rejected(self, repository):
        candle = make_candle(timeframe="10m")

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_invalid_symbol_is_rejected(self, repository):
        candle = make_candle(symbol="")

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_invalid_timestamp_alignment_is_rejected(self, repository):
        candle = make_candle(timestamp=1700000041)

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_invalid_ohlc_relationship_is_rejected(self, repository):
        candle = make_candle(
            open_price=1.1000,
            high=1.0900,
            low=1.0950,
            close=1.1020,
        )

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_negative_volume_is_rejected(self, repository):
        candle = make_candle(volume=-10)

        with pytest.raises(RepositoryError):
            repository.save_candle(candle)

    def test_batch_save(self, repository):
        candles = [
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
            make_candle(timestamp=1700000160),
        ]

        result = repository.save_candles(candles)

        assert result["status"] == "SUCCESS"
        assert result["saved"] == 3
        assert repository.count_candles() == 3

    def test_batch_save_detects_existing_duplicates(self, repository):
        existing = make_candle(timestamp=1700000040)
        repository.save_candle(existing)

        candles = [
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
        ]

        result = repository.save_candles(candles)

        assert result["saved"] == 1
        assert result["duplicates"] == 1
        assert repository.count_candles() == 2

    def test_batch_save_rejects_invalid_candle(self, repository):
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

    def test_retrieves_candles_in_chronological_order(self, repository):
        candles = [
            make_candle(timestamp=1700000160),
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
        ]

        repository.save_candles(candles)

        result = repository.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
        )

        timestamps = [candle["time"] for candle in result]

        assert timestamps == sorted(timestamps)

    def test_retrieves_only_requested_symbol(self, repository):
        repository.save_candle(
            make_candle(symbol="EURUSD")
        )

        repository.save_candle(
            make_candle(
                symbol="GBPUSD",
                timestamp=1700000040,
            )
        )

        result = repository.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
        )

        assert len(result) == 1
        assert result[0]["symbol"] == "EURUSD"

    def test_normal_and_otc_are_separate(self, repository):
        repository.save_candle(
            make_candle(market="NORMAL")
        )

        repository.save_candle(
            make_candle(market="OTC")
        )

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

    def test_retrieves_candles_with_limit(self, repository):
        candles = [
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
            make_candle(timestamp=1700000160),
        ]

        repository.save_candles(candles)

        result = repository.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
            limit=2,
        )

        assert len(result) == 2

    def test_retrieves_candles_with_start_time(self, repository):
        repository.save_candles([
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
            make_candle(timestamp=1700000160),
        ])

        result = repository.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
            start_time=1700000100,
        )

        assert all(
            candle["time"] >= 1700000100
            for candle in result
        )

    def test_retrieves_candles_with_end_time(self, repository):
        repository.save_candles([
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
            make_candle(timestamp=1700000160),
        ])

        result = repository.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
            end_time=1700000100,
        )

        assert all(
            candle["time"] <= 1700000100
            for candle in result
        )

    def test_counts_all_candles(self, repository):
        repository.save_candles([
            make_candle(timestamp=1700000040),
            make_candle(timestamp=1700000100),
            make_candle(timestamp=1700000160),
        ])

        assert repository.count_candles() == 3

    def test_counts_by_symbol(self, repository):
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

        result = repository.count_candles(
            symbol="EURUSD"
        )

        assert result == 1

    def test_counts_by_market(self, repository):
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

    def test_delete_candles_by_symbol(self, repository):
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

        repository.delete_candles(
            symbol="EURUSD"
        )

        assert repository.count_candles() == 1
        assert repository.count_candles(
            symbol="EURUSD"
        ) == 0

    def test_delete_candles_by_market(self, repository):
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

        repository.delete_candles(
            market="OTC"
        )

        assert repository.count_candles(
            market="OTC"
        ) == 0

        assert repository.count_candles(
            market="NORMAL"
        ) == 1

    def test_data_persists_after_reopening_repository(self, tmp_path):
        database_path = tmp_path / "persistent.db"
        database_url = f"sqlite:///{database_path}"

        first_repository = CandleRepository(
            database_url=database_url
        )

        first_repository.save_candle(
            make_candle()
        )

        first_repository.close()

        second_repository = CandleRepository(
            database_url=database_url
        )

        result = second_repository.get_candles(
            symbol="EURUSD",
            market="NORMAL",
            timeframe="1m",
        )

        assert len(result) == 1
        assert result[0]["symbol"] == "EURUSD"

        second_repository.close()
from scripts.audit_candle_database import audit_rows, audit_database
from database.candle_repository import Base, MarketCandle

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def candle(
    *,
    symbol="EURUSD",
    market="NORMAL",
    timeframe="1m",
    time=1700000040,
    open_price=1.1000,
    high=1.1050,
    low=1.0950,
    close=1.1020,
):
    return {
        "symbol": symbol,
        "market": market,
        "timeframe": timeframe,
        "time": time,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
    }


def test_empty_database_is_insufficient_data():
    report = audit_rows([], now_timestamp=1700001000)

    assert report["overall_status"] == "INSUFFICIENT_DATA"
    assert report["summary"]["total_rows_read"] == 0


def test_contiguous_candles_pass():
    report = audit_rows(
        [
            candle(time=1700000040),
            candle(time=1700000100),
            candle(time=1700000160),
        ],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "PASS"
    assert report["summary"]["missing_intervals"] == 0


def test_missing_interval_is_reported_as_warning():
    report = audit_rows(
        [
            candle(time=1700000040),
            candle(time=1700000160),
        ],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "WARNING"
    assert report["summary"]["missing_intervals"] == 1
    assert report["series"][0]["gap_count"] == 1


def test_normal_and_otc_are_separate_series():
    report = audit_rows(
        [
            candle(market="NORMAL", time=1700000040),
            candle(market="OTC", time=1700000040),
        ],
        now_timestamp=1700000200,
    )

    assert len(report["series"]) == 2
    assert {item["market"] for item in report["series"]} == {"NORMAL", "OTC"}


def test_invalid_ohlc_is_reported():
    report = audit_rows(
        [candle(high=1.0900)],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "FAIL"
    assert report["summary"]["invalid_rows"] == 1
    assert "HIGH_BELOW_LOW" in report["invalid_records"][0]["errors"]


def test_misaligned_timestamp_is_reported():
    report = audit_rows(
        [candle(time=1700000041)],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "FAIL"
    assert "MISALIGNED_TIMESTAMP" in report["invalid_records"][0]["errors"]


def test_duplicate_candle_identity_is_reported():
    row = candle()
    report = audit_rows(
        [row, dict(row)],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "FAIL"
    assert report["summary"]["duplicate_candle_keys"] == 1


def test_future_timestamp_is_reported():
    report = audit_rows(
        [candle(time=1700001000)],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "FAIL"
    assert report["summary"]["future_timestamps"] == 1


def test_different_symbols_do_not_share_gap_calculations():
    report = audit_rows(
        [
            candle(symbol="EURUSD", time=1700000040),
            candle(symbol="GBPUSD", time=1700000160),
        ],
        now_timestamp=1700000200,
    )

    assert report["overall_status"] == "PASS"
    assert report["summary"]["missing_intervals"] == 0
    assert len(report["series"]) == 2


def test_database_audit_reads_actual_market_candle_model(tmp_path):
    database_path = tmp_path / "audit.sqlite"
    database_url = f"sqlite:///{database_path}"
    setup_engine = create_engine(database_url)
    Base.metadata.create_all(setup_engine)
    factory = sessionmaker(bind=setup_engine)

    try:
        with factory() as session:
            session.add(
                MarketCandle(
                    symbol="EURUSD",
                    market="NORMAL",
                    timeframe="1m",
                    time=1700000040,
                    open=1.1000,
                    high=1.1050,
                    low=1.0950,
                    close=1.1020,
                    volume=12,
                    provider="TEST",
                )
            )
            session.commit()
    finally:
        setup_engine.dispose()

    report = audit_database(database_url)

    assert report["overall_status"] == "PASS"
    assert report["summary"]["total_rows_read"] == 1
    assert report["series"][0]["symbol"] == "EURUSD"
    assert report["series"][0]["market"] == "NORMAL"

from datetime import datetime, timedelta, timezone
import json

from sqlalchemy import create_engine

from services.signal_history import SignalHistoryRepository


def test_signal_history_persists_diagnostics_and_exports_jsonl():
    engine = create_engine("sqlite:///:memory:")
    repository = SignalHistoryRepository(engine=engine)
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    repository.record_signal(
        chat_id=123,
        symbol="EURUSD",
        market="NORMAL",
        direction="BUY",
        timeframe="1m",
        expiration="1m",
        payout_percent=87,
        reference_price=1.1,
        quote_timestamp=now,
        planned_entry_at=now + timedelta(minutes=1),
        planned_expiry_at=now + timedelta(minutes=2),
        diagnostics={
            "available": True,
            "rsi14": 58.2,
            "regime": "TRENDING_UP",
            "strategy_checks": {"ema20": {"passed": True}},
        },
        strategy_family="original_four_indicator_confluence",
        qualification_score=100,
    )

    payload = repository.autopsy_jsonl(chat_id=123)
    record = json.loads(payload.strip())

    assert record["symbol"] == "EURUSD"
    assert record["direction"] == "BUY"
    assert record["strategy"]["name"] == "original_four_indicator_confluence"
    assert record["strategy"]["qualification_score"] == 100
    assert record["diagnostics"]["rsi14"] == 58.2
    assert record["entry_time_utc_epoch"] == int((now + timedelta(minutes=1)).timestamp())
    assert record["outcome"] == "UNKNOWN"
    assert record["platform_settlement_verified"] is False
    assert repository.autopsy_jsonl(chat_id=999) == ""
    repository.close()


def test_existing_database_is_migrated_without_losing_signal_rows(tmp_path):
    from sqlalchemy import text

    path = tmp_path / "legacy.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TABLE signal_history_records (
                id INTEGER PRIMARY KEY,
                signal_id VARCHAR(36) NOT NULL,
                chat_id VARCHAR(64) NOT NULL,
                symbol VARCHAR(40) NOT NULL,
                market VARCHAR(10) NOT NULL,
                direction VARCHAR(8) NOT NULL,
                timeframe VARCHAR(10) NOT NULL,
                expiration VARCHAR(10) NOT NULL,
                payout_percent FLOAT NOT NULL,
                reference_price FLOAT NOT NULL,
                quote_timestamp DATETIME NOT NULL,
                planned_entry_at DATETIME NOT NULL,
                planned_expiry_at DATETIME NOT NULL,
                entry_price FLOAT,
                expiry_price FLOAT,
                outcome VARCHAR(24) NOT NULL,
                verification_note TEXT NOT NULL,
                created_at DATETIME NOT NULL
            )
        """)
        connection.exec_driver_sql("""
            INSERT INTO signal_history_records
            (id, signal_id, chat_id, symbol, market, direction, timeframe, expiration,
             payout_percent, reference_price, quote_timestamp, planned_entry_at,
             planned_expiry_at, outcome, verification_note, created_at)
            VALUES (1, 'old-id', '123', 'EURUSD', 'NORMAL', 'BUY', '1m', '1m',
                    85, 1.1, '2027-01-02 12:00:00', '2027-01-02 12:01:00',
                    '2027-01-02 12:02:00', 'UNVERIFIED', 'legacy', '2027-01-02 12:00:00')
        """)
    engine.dispose()

    migrated = SignalHistoryRepository(database_url=f"sqlite:///{path}")
    with migrated.engine.connect() as connection:
        row = connection.execute(text(
            "SELECT signal_id, strategy_family, diagnostics_json FROM signal_history_records"
        )).one()
    assert row.signal_id == "old-id"
    assert row.strategy_family == "unknown"
    assert row.diagnostics_json is None
    migrated.close()


def test_export_limit_is_validated():
    repository = SignalHistoryRepository(engine=create_engine("sqlite:///:memory:"))
    try:
        import pytest
        with pytest.raises(ValueError):
            repository.autopsy_jsonl(chat_id=1, limit=0)
    finally:
        repository.close()

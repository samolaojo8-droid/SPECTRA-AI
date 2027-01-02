import json

import pytest

from research.demo_observation_ledger import (
    build_observation_ledger,
    write_observation_ledger,
)


def sample_record():
    return {
        "symbol": "EURUSD",
        "market": "NORMAL",
        "signal": "BUY",
        "score": 100,
        "signal_time": 1_800_000_060,
        "entry_price": 1.1234,
        "exit_price": 1.1238,
        "result": "WIN",
        "status": "EVALUATED",
        "diagnostics": {
            "available": True,
            "calculation": "POINT_IN_TIME_CANDLES_ONLY",
            "regime": "TRENDING_UP",
            "strategy_checks": {
                "ema20": {"passed": True},
                "ema50": {"passed": True},
                "rsi14": {"passed": True},
                "williams_fractals": {"passed": True},
            },
        },
    }


def test_ledger_keeps_platform_payout_and_settlement_unknown():
    entry = build_observation_ledger(
        [sample_record()], symbol="EURUSD", market="NORMAL",
        dataset_sha256="abc123",
    )[0]
    assert entry["qualification_score"] == 100
    assert entry["strategy"]["checks"]["williams_fractals"]["passed"] is True
    assert entry["payout"]["value_percent"] is None
    assert entry["payout"]["status"] == "UNKNOWN_NOT_COLLECTED"
    assert entry["platform_settlement"]["result"] is None
    assert entry["platform_settlement"]["verified"] is False
    assert entry["candle_proxy_outcome"]["result"] == "WIN"
    assert entry["entry_observation"]["quote_verified"] is False
    assert entry["data_quality"]["dataset_sha256"] == "abc123"


def test_ledger_timestamps_are_explicit_and_one_minute_apart():
    entry = build_observation_ledger(
        [sample_record()], symbol="EURUSD", market="NORMAL"
    )[0]
    assert entry["signal_candle_close_time_utc_epoch"] == 1_800_000_000
    assert entry["entry_time_utc_epoch"] == 1_800_000_060
    assert entry["expiry_time_utc_epoch"] == 1_800_000_120


def test_ledger_rejects_non_baseline_timeframe_or_expiry():
    with pytest.raises(ValueError):
        build_observation_ledger(
            [sample_record()], symbol="EURUSD", market="NORMAL",
            expiry_seconds=120,
        )


def test_ledger_appends_jsonl_without_overwriting(tmp_path):
    path = tmp_path / "observations.jsonl"
    entry = build_observation_ledger(
        [sample_record()], symbol="EURUSD", market="NORMAL"
    )[0]
    write_observation_ledger(path, [entry])
    write_observation_ledger(path, [entry])
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 2

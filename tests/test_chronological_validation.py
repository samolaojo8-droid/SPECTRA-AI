from scripts.chronological_validation import evaluate_asset


def make_payload(count=420):
    candles = []
    base = 1.1
    for i in range(count):
        # Smooth deterministic movement with valid, non-zero OHLC.
        close = base + 0.0002 * i + 0.002 * ((-1) ** (i // 5))
        open_price = close - 0.0001
        high = max(open_price, close) + 0.0002
        low = min(open_price, close) - 0.0002
        candles.append({
            "timestamp": 1_700_000_040 + i * 60,
            "open": str(open_price),
            "high": str(high),
            "low": str(low),
            "close": str(close),
        })
    return {
        "symbol": "TEST_otc",
        "market": "OTC",
        "timeframe": "1m",
        "candles": candles,
    }


def test_holdout_starts_at_chronological_70_percent_boundary():
    payload = make_payload()
    report = evaluate_asset(payload)
    expected_index = int(len(payload["candles"]) * 0.70)
    assert report["unseen_holdout"]["first_timestamp"] == payload["candles"][expected_index]["timestamp"]
    assert report["development"]["last_timestamp"] < report["unseen_holdout"]["first_timestamp"]
    assert report["holdout_used_for_tuning"] is False


def test_holdout_signals_do_not_precede_split():
    report = evaluate_asset(make_payload())
    boundary = report["unseen_holdout"]["first_timestamp"]
    baseline_first = report["unseen_holdout"]["first_baseline_signal_timestamp"]
    trend_first = report["unseen_holdout"]["first_trend_signal_timestamp"]
    assert baseline_first is None or baseline_first >= boundary
    assert trend_first is None or trend_first >= boundary


def test_short_history_is_rejected():
    import pytest
    with pytest.raises(ValueError, match="400 contiguous candles"):
        evaluate_asset(make_payload(399))

import numpy as np
import pytest

from research.trade_autopsy import TradeAutopsy, build_trade_snapshot


def make_candles(count=100):
    rows = []
    for index in range(count):
        close = 100 + index * 0.08 + np.sin(index / 4) * 0.03
        rows.append({
            "open": close - 0.02,
            "high": close + 0.05,
            "low": close - 0.05,
            "close": close,
        })
    return rows


def test_snapshot_contains_point_in_time_indicator_and_structure_data():
    candles = make_candles()
    indicators = {
        "ema20": 107.0,
        "ema50": 106.0,
        "rsi": 58.0,
        "price": candles[-1]["close"],
    }
    decision = {
        "signal": "BUY",
        "checks": {
            "williams_fractals": {"structure": "BULLISH"},
        },
    }

    snapshot = build_trade_snapshot(candles, indicators, decision)

    assert snapshot["available"] is True
    assert snapshot["calculation"] == "POINT_IN_TIME_CANDLES_ONLY"
    assert snapshot["rsi14"] == 58.0
    assert snapshot["fractal_structure"] == "BULLISH"
    assert snapshot["regime_method"].startswith("HEURISTIC")
    assert "price_distance_from_ema20_atr" in snapshot


def test_snapshot_rejects_insufficient_history():
    result = build_trade_snapshot(
        make_candles(30),
        {"ema20": 1, "ema50": 1, "rsi": 50, "price": 1},
        {},
    )
    assert result == {
        "available": False,
        "reason": "INSUFFICIENT_OR_INVALID_HISTORY",
    }


def test_autopsy_summarizes_wins_losses_pushes_and_individual_reviews():
    records = []
    for index in range(40):
        result = "WIN" if index < 22 else "LOSS" if index < 37 else "PUSH"
        records.append({
            "symbol": "EURUSD",
            "signal": "BUY",
            "result": result,
            "diagnostics": {
                "available": True,
                "regime": "RANGING_OR_WEAK_TREND",
                "fractal_structure": "BULLISH",
                "rsi14": 53.0,
                "ema20_ema50_gap_atr": 0.1,
                "price_distance_from_ema20_atr": 1.8,
                "ema20_slope_5_candles_atr": -0.1,
                "last_candle_body_to_range": 0.1,
            },
        })

    report = TradeAutopsy(minimum_group_sample=10).generate(records)

    assert report["summary"]["total_outcomes"] == 40
    assert report["summary"]["decisive_trades"] == 37
    assert report["summary"]["wins"] == 22
    assert report["summary"]["losses"] == 15
    assert report["summary"]["pushes"] == 3
    assert report["summary"]["strategy_changed"] if "strategy_changed" in report["summary"] else True
    assert report["individual_reviews"][22]["autopsy"]
    assert report["research_only"] is True
    assert report["trading_enabled"] is False
    assert report["strategy_changed"] is False


def test_autopsy_does_not_claim_causation():
    report = TradeAutopsy().generate([])
    assert "not proven causes" in report["interpretation_warning"]
    assert report["summary"]["win_rate_percent"] is None

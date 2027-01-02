import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from data.market_data import MarketDataError
from engine.analysis_pipeline import AnalysisPipeline


def run_async(coroutine):
    return asyncio.run(coroutine)


def make_candles(count=100):
    candles = []

    for i in range(count):
        price = 1.1000 + i * 0.0001

        candles.append({
            "time": 1700000000 + i * 60,
            "open": price,
            "high": price + 0.0005,
            "low": price - 0.0005,
            "close": price + 0.0002,
        })

    return candles


def make_market_data(candles=None, gaps=None):
    candles = candles or make_candles()

    return {
        "symbol": "EURUSD",
        "market": "NORMAL",
        "timeframe": "1m",
        "provider": "pocket-option",
        "retrieved_at": "2026-12-27T00:00:00+00:00",
        "candles": candles,
        "count": len(candles),
        "gaps": gaps or [],
        "signal_ready": False,
    }


def make_pipeline(
    market_data=None,
    indicator_result=None,
    strategy_result=None,
):
    data_client = MagicMock()

    data_client.get_candles = AsyncMock(
        return_value=market_data or make_market_data()
    )

    indicators = MagicMock()

    indicators.analyze.return_value = (
        indicator_result or {
            "price": 1.11,
            "ema20": 1.109,
            "ema50": 1.108,
            "rsi": 58,
            "trend": "BULLISH",
        }
    )

    strategy = MagicMock()
    strategy.MIN_SCORE = 80

    strategy.analyze.return_value = (
        strategy_result or {
            "signal": "BUY",
            "score": 85,
            "qualified": True,
            "reasons": ["Bullish trend confirmed"],
        }
    )

    pipeline = AnalysisPipeline(
        market_data_client=data_client,
        indicator_engine=indicators,
        strategy_engine=strategy,
    )

    return pipeline, data_client, indicators, strategy


def test_pipeline_returns_qualified_buy_signal():
    pipeline, _, indicators, strategy = make_pipeline()

    result = run_async(
        pipeline.analyze("EURUSD", "NORMAL", "1m")
    )

    assert result["status"] == "SUCCESS"
    assert result["signal"] == "BUY"
    assert result["qualified"] is True
    assert result["signal_ready"] is True
    assert result["execution"] == "MANUAL_ONLY"

    indicators.analyze.assert_called_once()
    strategy.analyze.assert_called_once()


def test_pipeline_returns_qualified_sell_signal():
    pipeline, _, _, _ = make_pipeline(
        strategy_result={
            "signal": "SELL",
            "score": 90,
            "qualified": True,
            "reasons": ["Bearish trend confirmed"],
        }
    )

    result = run_async(
        pipeline.analyze("EURUSD")
    )

    assert result["signal"] == "SELL"
    assert result["qualified"] is True


def test_unqualified_strategy_returns_wait():
    pipeline, _, _, _ = make_pipeline(
        strategy_result={
            "signal": "BUY",
            "score": 65,
            "qualified": False,
            "reasons": [],
        }
    )

    result = run_async(
        pipeline.analyze("EURUSD")
    )

    assert result["signal"] == "WAIT"
    assert result["qualified"] is False
    assert result["signal_ready"] is False


def test_score_below_minimum_returns_wait():
    pipeline, _, _, _ = make_pipeline(
        strategy_result={
            "signal": "BUY",
            "score": 75,
            "qualified": True,
            "reasons": [],
        }
    )

    result = run_async(
        pipeline.analyze("EURUSD")
    )

    assert result["signal"] == "WAIT"
    assert result["qualified"] is False


def test_missing_candles_reject_analysis():
    market_data = make_market_data(
        gaps=[
            {
                "after": 1700000000,
                "before": 1700000180,
                "missing_candles": 2,
                "interval_seconds": 180,
            }
        ]
    )

    pipeline, _, indicators, strategy = make_pipeline(
        market_data=market_data
    )

    result = run_async(
        pipeline.analyze("EURUSD")
    )

    assert result["status"] == "REJECTED"
    assert result["signal"] == "NO TRADE"
    assert result["qualified"] is False
    assert result["signal_ready"] is False

    indicators.analyze.assert_not_called()
    strategy.analyze.assert_not_called()


def test_insufficient_candles_raise_error():
    market_data = make_market_data(
        candles=make_candles(40)
    )

    pipeline, _, indicators, strategy = make_pipeline(
        market_data=market_data
    )

    with pytest.raises(
        MarketDataError,
        match="Insufficient candles",
    ):
        run_async(
            pipeline.analyze("EURUSD")
        )

    indicators.analyze.assert_not_called()
    strategy.analyze.assert_not_called()


def test_market_data_error_is_propagated():
    pipeline, data_client, _, _ = make_pipeline()

    data_client.get_candles.side_effect = (
        MarketDataError("Provider unavailable")
    )

    with pytest.raises(
        MarketDataError,
        match="Provider unavailable",
    ):
        run_async(
            pipeline.analyze("EURUSD")
        )


def test_pipeline_passes_requested_parameters():
    pipeline, data_client, _, _ = make_pipeline()

    run_async(
        pipeline.analyze(
            symbol="GBPUSD",
            market="OTC",
            timeframe="5m",
            limit=500,
        )
    )

    data_client.get_candles.assert_awaited_once_with(
        symbol="GBPUSD",
        market="OTC",
        timeframe="5m",
        limit=500,
    )


def test_pipeline_returns_market_metadata():
    pipeline, _, _, _ = make_pipeline()

    result = run_async(
        pipeline.analyze("EURUSD")
    )

    assert result["symbol"] == "EURUSD"
    assert result["market"] == "NORMAL"
    assert result["timeframe"] == "1m"
    assert result["provider"] == "pocket-option"
    assert result["candles_analyzed"] == 100


def test_pipeline_never_places_trades():
    pipeline, _, _, _ = make_pipeline()

    result = run_async(
        pipeline.analyze("EURUSD")
    )

    assert result["execution"] == "MANUAL_ONLY"
    assert "place_order" not in result
    assert "execute_trade" not in result


def test_zero_gap_metadata_does_not_reject_analysis():
    market_data = make_market_data(
        gaps={"runs": 0, "missingBars": 0}
    )
    pipeline, _, _, _ = make_pipeline(market_data=market_data)
    result = run_async(pipeline.analyze("EURUSD"))
    assert result["status"] == "SUCCESS"
    assert result["signal"] == "BUY"



def test_pipeline_can_attach_seven_component_candidate_without_changing_baseline():
    pipeline, _, indicators, strategy = make_pipeline()
    result = run_async(
        pipeline.analyze("EURUSD", "NORMAL", "1m", include_research=True)
    )
    assert result["signal"] == "BUY"
    assert result["qualified"] is True
    assert result["seven_component_research"]["research_only"] is True
    assert result["seven_component_research"]["production_enabled"] is False
    assert result["seven_component_research"]["trading_enabled"] is False
    strategy.analyze.assert_called_once()


def test_pipeline_attaches_point_in_time_diagnostics_for_research_signal():
    pipeline, _, _, _ = make_pipeline()
    result = run_async(
        pipeline.analyze("EURUSD", "NORMAL", "1m", include_research=True)
    )
    assert result["diagnostics"]["available"] is True
    assert result["diagnostics"]["calculation"] == "POINT_IN_TIME_CANDLES_ONLY"
    assert result["diagnostics"]["rsi14"] == 58
    assert result["signal"] == "BUY"
    assert result["seven_component_research"]["trading_enabled"] is False

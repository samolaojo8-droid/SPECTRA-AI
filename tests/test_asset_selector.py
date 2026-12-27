import asyncio
import math

import pytest

from engine.asset_selector import AssetSelector
from data.market_data import MarketDataError


# ============================================================
# MOCK MARKET DATA CLIENT
# ============================================================

class FakeMarketDataClient:

    def __init__(self, symbols=None):
        self.symbols = symbols if symbols is not None else []
        self.calls = []

    async def get_symbols(self, market):

        self.calls.append(market)

        return self.symbols


# ============================================================
# MOCK ANALYSIS PIPELINE
# ============================================================

class FakeAnalysisPipeline:

    def __init__(self, results=None, failures=None):

        self.results = results or {}
        self.failures = failures or {}
        self.calls = []

    async def analyze(
        self,
        symbol,
        market,
        timeframe,
        limit,
    ):

        self.calls.append({
            "symbol": symbol,
            "market": market,
            "timeframe": timeframe,
            "limit": limit,
        })

        if symbol in self.failures:
            raise self.failures[symbol]

        if symbol not in self.results:
            raise MarketDataError(
                f"No analysis available for {symbol}"
            )

        return self.results[symbol]


# ============================================================
# TEST DATA FACTORY
# ============================================================

def make_result(
    symbol,
    score,
    signal="BUY",
    qualified=True,
    status="SUCCESS",
):

    return {
        "status": status,
        "symbol": symbol,
        "market": "NORMAL",
        "timeframe": "1m",
        "signal": signal,
        "score": score,
        "qualified": qualified,
    }


def make_selector(
    symbols=None,
    results=None,
    failures=None,
    max_assets=10,
    minimum_score=80,
):

    market_data = FakeMarketDataClient(
        symbols=symbols
    )

    pipeline = FakeAnalysisPipeline(
        results=results,
        failures=failures,
    )

    selector = AssetSelector(
        market_data_client=market_data,
        analysis_pipeline=pipeline,
        max_assets=max_assets,
        minimum_score=minimum_score,
    )

    return selector, market_data, pipeline


# ============================================================
# CONFIGURATION VALIDATION
# ============================================================

@pytest.mark.parametrize(
    "max_assets",
    [
        0,
        -1,
        -10,
        1.5,
        "10",
        None,
        True,
    ],
)
def test_invalid_max_assets_rejected(max_assets):

    with pytest.raises(ValueError):

        AssetSelector(
            max_assets=max_assets
        )


@pytest.mark.parametrize(
    "minimum_score",
    [
        -1,
        101,
        float("nan"),
        float("inf"),
        float("-inf"),
        "80",
        None,
        True,
    ],
)
def test_invalid_minimum_score_rejected(minimum_score):

    with pytest.raises(ValueError):

        AssetSelector(
            minimum_score=minimum_score
        )


def test_valid_configuration_accepted():

    selector = AssetSelector(
        max_assets=5,
        minimum_score=85,
    )

    assert selector.max_assets == 5

    assert selector.minimum_score == 85


# ============================================================
# SYMBOL NORMALIZATION
# ============================================================

def test_normalize_string_symbols():

    result = AssetSelector.normalize_symbols([
        "EURUSD",
        "GBPUSD",
        "USDJPY",
    ])

    assert result == [
        "EURUSD",
        "GBPUSD",
        "USDJPY",
    ]


def test_normalize_dictionary_symbols():

    result = AssetSelector.normalize_symbols([
        {"symbol": "EURUSD"},
        {"symbol": "GBPUSD"},
        {"name": "USDJPY"},
        {"ticker": "XAUUSD"},
    ])

    assert result == [
        "EURUSD",
        "GBPUSD",
        "USDJPY",
        "XAUUSD",
    ]


def test_normalize_removes_duplicates():

    result = AssetSelector.normalize_symbols([
        "EURUSD",
        "GBPUSD",
        "EURUSD",
        {"symbol": "GBPUSD"},
    ])

    assert result == [
        "EURUSD",
        "GBPUSD",
    ]


def test_normalize_ignores_invalid_entries():

    result = AssetSelector.normalize_symbols([
        "EURUSD",
        "",
        None,
        123,
        {},
        {"symbol": "GBPUSD"},
    ])

    assert result == [
        "EURUSD",
        "GBPUSD",
    ]


def test_normalize_strips_whitespace():

    result = AssetSelector.normalize_symbols([
        " EURUSD ",
        " GBPUSD ",
    ])

    assert result == [
        "EURUSD",
        "GBPUSD",
    ]


def test_normalize_rejects_non_list_response():

    with pytest.raises(MarketDataError):

        AssetSelector.normalize_symbols(
            {"symbols": ["EURUSD"]}
        )


# ============================================================
# ANALYSIS RESULT VALIDATION
# ============================================================

def test_valid_analysis_result_accepted():

    result = make_result(
        "EURUSD",
        90,
    )

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is True


@pytest.mark.parametrize(
    "result",
    [
        None,
        [],
        "invalid",
        123,
    ],
)
def test_non_dictionary_analysis_rejected(result):

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is False


def test_failed_analysis_status_rejected():

    result = make_result(
        "EURUSD",
        90,
        status="REJECTED",
    )

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is False


def test_wrong_asset_identity_rejected():

    result = make_result(
        "GBPUSD",
        95,
    )

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is False


@pytest.mark.parametrize(
    "score",
    [
        -1,
        101,
        float("nan"),
        float("inf"),
        float("-inf"),
        "90",
        None,
        True,
    ],
)
def test_invalid_scores_rejected(score):

    result = make_result(
        "EURUSD",
        score,
    )

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is False


@pytest.mark.parametrize(
    "signal",
    [
        "HOLD",
        "WAITING",
        "NO TRADE",
        "",
        None,
        123,
    ],
)
def test_invalid_signals_rejected(signal):

    result = make_result(
        "EURUSD",
        90,
        signal=signal,
    )

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is False


@pytest.mark.parametrize(
    "qualified",
    [
        "True",
        1,
        0,
        None,
    ],
)
def test_non_boolean_qualification_rejected(qualified):

    result = make_result(
        "EURUSD",
        90,
        qualified=qualified,
    )

    assert AssetSelector.validate_analysis_result(
        result,
        "EURUSD",
    ) is False


# ============================================================
# EMPTY MARKET TESTS
# ============================================================

def test_no_assets_returns_no_trade():

    async def scenario():

        selector, _, _ = make_selector(
            symbols=[]
        )

        result = await selector.select_asset()

        assert result["status"] == "NO_ASSETS"

        assert result["signal"] == "NO TRADE"

        assert result["qualified"] is False

    asyncio.run(scenario())


def test_invalid_symbol_entries_return_no_assets():

    async def scenario():

        selector, _, _ = make_selector(
            symbols=[
                "",
                None,
                123,
                {},
            ]
        )

        result = await selector.select_asset()

        assert result["status"] == "NO_ASSETS"

        assert result["signal"] == "NO TRADE"

    asyncio.run(scenario())


# ============================================================
# ASSET SELECTION TESTS
# ============================================================

def test_selects_highest_scoring_qualified_asset():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
                "USDJPY",
            ],

            results={
                "EURUSD": make_result("EURUSD", 82),
                "GBPUSD": make_result("GBPUSD", 95),
                "USDJPY": make_result("USDJPY", 88),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["selected_asset"] == "GBPUSD"

        assert result["score"] == 95

        assert result["signal"] == "BUY"

        assert result["qualified"] is True

        assert result["assets_examined"] == 3

        assert result["assets_analysed"] == 3

    asyncio.run(scenario())


def test_unqualified_asset_is_not_selected():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            results={
                "EURUSD": make_result(
                    "EURUSD",
                    99,
                    qualified=False,
                ),

                "GBPUSD": make_result(
                    "GBPUSD",
                    85,
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["selected_asset"] == "GBPUSD"

    asyncio.run(scenario())


def test_score_below_minimum_is_not_selected():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=["EURUSD"],

            results={
                "EURUSD": make_result(
                    "EURUSD",
                    75,
                ),
            },

            minimum_score=80,
        )

        result = await selector.select_asset()

        assert result["status"] == "NO_QUALIFIED_ASSET"

        assert result["signal"] == "NO TRADE"

        assert result["qualified"] is False

    asyncio.run(scenario())


def test_wait_signal_is_not_selected():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=["EURUSD"],

            results={
                "EURUSD": make_result(
                    "EURUSD",
                    95,
                    signal="WAIT",
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "NO_QUALIFIED_ASSET"

        assert result["signal"] == "NO TRADE"

    asyncio.run(scenario())


def test_sell_signal_can_be_selected():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=["GBPUSD"],

            results={
                "GBPUSD": make_result(
                    "GBPUSD",
                    91,
                    signal="SELL",
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["signal"] == "SELL"

        assert result["selected_asset"] == "GBPUSD"

    asyncio.run(scenario())


# ============================================================
# FAILED ANALYSIS TESTS
# ============================================================

def test_failed_asset_is_skipped():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            results={
                "GBPUSD": make_result(
                    "GBPUSD",
                    90,
                ),
            },

            failures={
                "EURUSD": MarketDataError(
                    "Market data unavailable"
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["selected_asset"] == "GBPUSD"

        assert result["assets_examined"] == 2

        assert result["assets_analysed"] == 1

        assert result["failed_assets"] == ["EURUSD"]

    asyncio.run(scenario())


def test_all_failed_analyses_return_analysis_failed():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            failures={
                "EURUSD": MarketDataError("First failed"),
                "GBPUSD": MarketDataError("Second failed"),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "ANALYSIS_FAILED"

        assert result["signal"] == "NO TRADE"

        assert result["qualified"] is False

        assert result["assets_examined"] == 2

        assert result["assets_analysed"] == 0

    asyncio.run(scenario())


def test_unexpected_error_does_not_stop_scanning():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            results={
                "GBPUSD": make_result(
                    "GBPUSD",
                    90,
                ),
            },

            failures={
                "EURUSD": RuntimeError(
                    "Unexpected provider error"
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["selected_asset"] == "GBPUSD"

    asyncio.run(scenario())


# ============================================================
# MALFORMED RESULT TESTS
# ============================================================

def test_malformed_result_is_skipped():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            results={
                "EURUSD": {
                    "status": "SUCCESS",
                    "symbol": "EURUSD",
                    "score": float("nan"),
                    "signal": "BUY",
                    "qualified": True,
                },

                "GBPUSD": make_result(
                    "GBPUSD",
                    90,
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["selected_asset"] == "GBPUSD"

        assert result["assets_analysed"] == 1

        assert result["failed_assets"] == ["EURUSD"]

    asyncio.run(scenario())


def test_wrong_symbol_result_is_skipped():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            results={
                "EURUSD": make_result(
                    "GBPUSD",
                    99,
                ),

                "GBPUSD": make_result(
                    "GBPUSD",
                    85,
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "SELECTED"

        assert result["selected_asset"] == "GBPUSD"

    asyncio.run(scenario())


def test_failed_status_cannot_be_selected():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=["EURUSD"],

            results={
                "EURUSD": make_result(
                    "EURUSD",
                    99,
                    status="REJECTED",
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "ANALYSIS_FAILED"

        assert result["signal"] == "NO TRADE"

    asyncio.run(scenario())


# ============================================================
# SCAN LIMIT TESTS
# ============================================================

def test_selector_respects_max_assets():

    async def scenario():

        symbols = [
            "EURUSD",
            "GBPUSD",
            "USDJPY",
            "USDCAD",
            "AUDUSD",
        ]

        results = {
            symbol: make_result(
                symbol,
                85,
            )
            for symbol in symbols
        }

        selector, _, pipeline = make_selector(
            symbols=symbols,
            results=results,
            max_assets=2,
        )

        result = await selector.select_asset()

        assert result["assets_examined"] == 2

        assert result["assets_analysed"] == 2

        assert len(pipeline.calls) == 2

    asyncio.run(scenario())


# ============================================================
# ARGUMENT FORWARDING TESTS
# ============================================================

def test_market_timeframe_and_limit_are_forwarded():

    async def scenario():

        selector, market_data, pipeline = make_selector(

            symbols=["EURUSD"],

            results={
                "EURUSD": make_result(
                    "EURUSD",
                    90,
                ),
            },
        )

        await selector.select_asset(
            market="OTC",
            timeframe="5m",
            limit=500,
        )

        assert market_data.calls == ["OTC"]

        assert pipeline.calls[0] == {
            "symbol": "EURUSD",
            "market": "OTC",
            "timeframe": "5m",
            "limit": 500,
        }

    asyncio.run(scenario())


# ============================================================
# BEST CANDIDATE TESTS
# ============================================================

def test_returns_best_candidate_when_none_qualifies():

    async def scenario():

        selector, _, _ = make_selector(

            symbols=[
                "EURUSD",
                "GBPUSD",
            ],

            results={
                "EURUSD": make_result(
                    "EURUSD",
                    65,
                    qualified=False,
                ),

                "GBPUSD": make_result(
                    "GBPUSD",
                    72,
                    qualified=False,
                ),
            },
        )

        result = await selector.select_asset()

        assert result["status"] == "NO_QUALIFIED_ASSET"

        assert result["best_candidate"]["symbol"] == "GBPUSD"

        assert result["best_candidate"]["score"] == 72

        assert result["signal"] == "NO TRADE"

    asyncio.run(scenario())
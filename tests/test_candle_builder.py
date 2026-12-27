import pytest

from data.candle_builder import (
    CandleBuilder,
    CandleBuilderError,
)


def make_tick(
    symbol="EURUSD",
    market="NORMAL",
    price=1.0850,
    timestamp=1700000000,
):
    return {
        "event": "tick",
        "symbol": symbol,
        "market": market,
        "price": price,
        "time": timestamp,
    }


def make_builder(
    symbol="EURUSD",
    market="NORMAL",
    timeframe="1m",
):
    return CandleBuilder(
        symbol=symbol,
        market=market,
        timeframe=timeframe,
    )


def test_builder_initialization():
    builder = make_builder()

    assert builder.symbol == "EURUSD"
    assert builder.market == "NORMAL"
    assert builder.timeframe == "1m"
    assert builder.interval == 60


@pytest.mark.parametrize(
    "symbol,market,timeframe",
    [
        ("", "NORMAL", "1m"),
        ("EURUSD", "INVALID", "1m"),
        ("EURUSD", "NORMAL", "10m"),
        (None, "NORMAL", "1m"),
        ("EURUSD", None, "1m"),
        ("EURUSD", "NORMAL", None),
    ],
)
def test_invalid_initialization(symbol, market, timeframe):
    with pytest.raises(ValueError):
        CandleBuilder(
            symbol=symbol,
            market=market,
            timeframe=timeframe,
        )


@pytest.mark.parametrize(
    "timeframe,expected",
    [
        ("5s", 5),
        ("15s", 15),
        ("30s", 30),
        ("1m", 60),
        ("2m", 120),
        ("3m", 180),
        ("5m", 300),
    ],
)
def test_supported_timeframes(timeframe, expected):
    builder = make_builder(timeframe=timeframe)

    assert builder.interval == expected


def test_first_tick_creates_candle():
    builder = make_builder()

    result = builder.add_tick(
        make_tick(timestamp=1700000000)
    )

    assert result is None
    assert builder.current_candle is not None
    assert builder.current_candle["open"] == 1.085
    assert builder.current_candle["close"] == 1.085
    assert builder.current_candle["volume"] == 1


def test_multiple_ticks_update_candle():
    builder = make_builder()

    builder.add_tick(
        make_tick(price=1.0850, timestamp=1700000000)
    )

    builder.add_tick(
        make_tick(price=1.0870, timestamp=1700000010)
    )

    builder.add_tick(
        make_tick(price=1.0830, timestamp=1700000020)
    )

    candle = builder.current_candle

    assert candle["open"] == 1.0850
    assert candle["high"] == 1.0870
    assert candle["low"] == 1.0830
    assert candle["close"] == 1.0830
    assert candle["volume"] == 3


def test_new_interval_finalizes_previous_candle():
    builder = make_builder()

    builder.add_tick(
        make_tick(price=1.0850, timestamp=1700000000)
    )

    result = builder.add_tick(
        make_tick(price=1.0860, timestamp=1700000060)
    )

    assert result is not None
    assert result["complete"] is True
    assert result["open"] == 1.0850
    assert result["close"] == 1.0850

    assert builder.current_candle["open"] == 1.0860


def test_candle_timestamp_is_aligned_to_interval():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000025)
    )

    expected = (
        1700000025 // 60
    ) * 60

    assert builder.current_candle["time"] == expected


def test_missing_intervals_are_detected():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000000)
    )

    builder.add_tick(
        make_tick(timestamp=1700000180)
    )

    expected_missing = [
        1700000040,
        1700000100,
    ]

    assert builder.get_missing_intervals() == expected_missing


def test_missing_candles_are_not_fabricated():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000000)
    )

    builder.add_tick(
        make_tick(timestamp=1700000180)
    )

    assert len(builder.get_completed_candles()) == 1
    assert builder.current_candle["time"] == 1700000160


def test_out_of_order_tick_rejected():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000020)
    )

    with pytest.raises(
        CandleBuilderError,
        match="Out-of-order",
    ):
        builder.add_tick(
            make_tick(timestamp=1700000010)
        )

    assert builder.rejected_ticks == 1


def test_tick_from_earlier_candle_rejected():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000060)
    )

    with pytest.raises(
        CandleBuilderError,
        match="earlier candle",
    ):
        builder.add_tick(
            make_tick(timestamp=1700000000)
        )


@pytest.mark.parametrize(
    "price",
    [
        None,
        0,
        -1,
        float("inf"),
        float("nan"),
        True,
        "invalid",
    ],
)
def test_invalid_price_rejected(price):
    builder = make_builder()

    with pytest.raises(CandleBuilderError):
        builder.add_tick(
            make_tick(price=price)
        )

    assert builder.rejected_ticks == 1


@pytest.mark.parametrize(
    "timestamp",
    [
        None,
        0,
        -1,
        float("inf"),
        float("nan"),
        True,
        "invalid",
    ],
)
def test_invalid_timestamp_rejected(timestamp):
    builder = make_builder()

    with pytest.raises(CandleBuilderError):
        builder.add_tick(
            make_tick(timestamp=timestamp)
        )


def test_invalid_tick_rejected():
    builder = make_builder()

    with pytest.raises(CandleBuilderError):
        builder.add_tick(None)


def test_wrong_symbol_rejected():
    builder = make_builder()

    with pytest.raises(
        CandleBuilderError,
        match="symbol",
    ):
        builder.add_tick(
            make_tick(symbol="GBPUSD")
        )


def test_wrong_market_rejected():
    builder = make_builder()

    with pytest.raises(
        CandleBuilderError,
        match="market",
    ):
        builder.add_tick(
            make_tick(market="OTC")
        )


def test_missing_market_rejected():
    builder = make_builder()

    tick = make_tick()
    del tick["market"]

    with pytest.raises(
        CandleBuilderError,
        match="market",
    ):
        builder.add_tick(tick)


def test_otc_candles_are_supported():
    builder = make_builder(
        symbol="EURUSD",
        market="OTC",
    )

    builder.add_tick(
        make_tick(
            symbol="EURUSD",
            market="OTC",
        )
    )

    assert builder.current_candle["market"] == "OTC"


def test_normal_market_has_no_timezone_offset():
    builder = make_builder()

    timestamp = 1700000000

    builder.add_tick(
        make_tick(timestamp=timestamp)
    )

    expected = (timestamp // 60) * 60

    assert builder.current_candle["time"] == expected


def test_same_timestamp_ticks_are_allowed():
    builder = make_builder()

    builder.add_tick(
        make_tick(price=1.0850, timestamp=1700000000)
    )

    builder.add_tick(
        make_tick(price=1.0860, timestamp=1700000000)
    )

    assert builder.current_candle["volume"] == 2
    assert builder.current_candle["close"] == 1.0860


def test_add_event_ignores_non_tick_events():
    builder = make_builder()

    result = builder.add_event({
        "event": "connected",
        "message": "Stream connected",
    })

    assert result is None
    assert builder.current_candle is None


def test_add_event_processes_tick():
    builder = make_builder()

    result = builder.add_event(
        make_tick()
    )

    assert result is None
    assert builder.current_candle is not None


def test_add_event_rejects_invalid_event():
    builder = make_builder()

    with pytest.raises(CandleBuilderError):
        builder.add_event(None)


def test_close_current_finalizes_candle():
    builder = make_builder()

    builder.add_tick(make_tick())

    result = builder.close_current()

    assert result is not None
    assert result["complete"] is True
    assert builder.current_candle is None


def test_close_current_without_candle():
    builder = make_builder()

    assert builder.close_current() is None


def test_completed_candles_are_stored():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000000)
    )

    builder.add_tick(
        make_tick(timestamp=1700000060)
    )

    candles = builder.get_completed_candles()

    assert len(candles) == 1
    assert candles[0]["complete"] is True


def test_get_completed_candles_limit():
    builder = make_builder()

    timestamps = [
        1700000000,
        1700000060,
        1700000120,
        1700000180,
    ]

    for timestamp in timestamps:
        builder.add_tick(
            make_tick(timestamp=timestamp)
        )

    builder.close_current()

    candles = builder.get_completed_candles(limit=2)

    assert len(candles) == 2


@pytest.mark.parametrize(
    "limit",
    [0, -1, True, 1.5, "5"],
)
def test_invalid_completed_candle_limit(limit):
    builder = make_builder()

    with pytest.raises(ValueError):
        builder.get_completed_candles(limit=limit)


def test_get_completed_candles_returns_copies():
    builder = make_builder()

    builder.add_tick(make_tick())
    builder.close_current()

    candles = builder.get_completed_candles()

    candles[0]["close"] = 999

    assert builder.completed_candles[0]["close"] != 999


def test_status_reports_builder_state():
    builder = make_builder()

    builder.add_tick(make_tick())

    status = builder.get_status()

    assert status["symbol"] == "EURUSD"
    assert status["market"] == "NORMAL"
    assert status["timeframe"] == "1m"
    assert status["total_ticks"] == 1
    assert status["rejected_ticks"] == 0
    assert status["has_active_candle"] is True


def test_reset_clears_all_state():
    builder = make_builder()

    builder.add_tick(
        make_tick(timestamp=1700000000)
    )

    builder.add_tick(
        make_tick(timestamp=1700000060)
    )

    builder.reset()

    assert builder.current_candle is None
    assert builder.last_tick_time is None
    assert builder.last_tick_price is None
    assert builder.completed_candles == []
    assert builder.missing_intervals == []
    assert builder.total_ticks == 0
    assert builder.rejected_ticks == 0


def test_candle_volume_counts_ticks():
    builder = make_builder()

    for price in [1.0850, 1.0855, 1.0860, 1.0845]:
        builder.add_tick(
            make_tick(
                price=price,
                timestamp=1700000000,
            )
        )

    assert builder.current_candle["volume"] == 4


def test_high_and_low_remain_correct():
    builder = make_builder()

    prices = [1.0850, 1.0900, 1.0800, 1.0870]

    for price in prices:
        builder.add_tick(
            make_tick(
                price=price,
                timestamp=1700000000,
            )
        )

    assert builder.current_candle["high"] == 1.0900
    assert builder.current_candle["low"] == 1.0800
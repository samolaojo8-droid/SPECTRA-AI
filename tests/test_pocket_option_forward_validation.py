from scripts.pocket_option_forward_validation import (
    append_new_candles,
    collect_forward_candles,
    completed_candles,
)


def candle(timestamp):
    price = 1.1000 + timestamp / 10_000_000
    return {
        "time": timestamp,
        "open": price,
        "high": price + 0.0002,
        "low": price - 0.0002,
        "close": price + 0.0001,
        "volume": 10,
    }


def test_completed_candles_excludes_current_and_not_yet_closed_bars():
    now = 10_003
    rows = [candle(9_880), candle(9_940), candle(10_000)]

    completed = completed_candles({"candles": rows}, now)

    assert [row["time"] for row in completed] == [9_880, 9_940]


def test_append_new_candles_adds_only_contiguous_new_rows():
    rows = [candle(1_000), candle(1_060)]

    added = append_new_candles(rows, [
        candle(1_000),
        candle(1_060),
        candle(1_120),
        candle(1_180),
    ])

    assert added == 2
    assert [row["time"] for row in rows] == [1_000, 1_060, 1_120, 1_180]


def test_append_new_candles_rejects_missing_minute():
    rows = [candle(1_000), candle(1_060)]

    try:
        append_new_candles(rows, [candle(1_180)])
    except RuntimeError as exc:
        assert "Forward data gap detected" in str(exc)
    else:
        raise AssertionError("A missing candle must invalidate the collection.")


def test_collect_forward_candles_uses_new_closed_data_only():
    start = 2_000_000_000
    warmup = [candle(start - (119 - index) * 60) for index in range(120)]

    class FakeClock:
        value = start + 63

        def __call__(self):
            return self.value

    clock = FakeClock()

    async def fake_sleep(seconds):
        clock.value += seconds

    class FakeClient:
        calls = 0

        async def get_candles(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                rows = warmup
            else:
                count = self.calls - 1
                rows = warmup + [candle(start + index * 60) for index in range(1, count + 1)]
            return {
                "status": "SUCCESS",
                "provider": "pocket-option",
                "candles": rows,
            }

    result = __import__("asyncio").run(
        collect_forward_candles(
            FakeClient(),
            "EURUSD",
            "NORMAL",
            1,
            clock=clock,
            sleep=fake_sleep,
        )
    )

    assert result["warmup_candles"] == 120
    assert result["forward_candles"] == 2
    assert result["forward_start_time"] == start + 120
    assert result["forward_end_time"] == start + 120
    assert result["data_gaps"] == {"runs": 0, "missingBars": 0}

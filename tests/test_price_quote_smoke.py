import asyncio

from scripts import pocket_option_price_quote_smoke as smoke


def test_quote_smoke_reports_fresh_tick_without_recording_price(monkeypatch):
    class FakeQuote:
        def __init__(self, timeout, max_age_seconds):
            assert timeout == 12
            assert max_age_seconds == 3

        async def get_latest(self, symbol, market):
            return {
                "provider_symbol": f"{symbol[:-4]}_otc",
                "price": 123.45,
                "age_seconds": 0.25,
            }

    monkeypatch.setattr(smoke, "PocketOptionPriceQuote", FakeQuote)
    report = asyncio.run(smoke.run_smoke([("#AAPL_otc", "OTC")], 12, 3))
    assert report["fresh_ticks_received"] == 1
    assert report["failed"] == 0
    assert report["results"][0]["status"] == "FRESH_TICK_RECEIVED"
    assert "price" not in report["results"][0]
    assert report["raw_prices_recorded"] is False
    assert report["orders_placed"] is False


def test_quote_smoke_keeps_going_after_one_asset_times_out(monkeypatch):
    class FakeQuote:
        def __init__(self, timeout, max_age_seconds):
            pass

        async def get_latest(self, symbol, market):
            if symbol == "AEDCNY_otc":
                raise smoke.PriceQuoteError("Timed out waiting for a fresh tick.")
            return {
                "provider_symbol": symbol,
                "price": 1.2,
                "age_seconds": 0.1,
            }

    monkeypatch.setattr(smoke, "PocketOptionPriceQuote", FakeQuote)
    report = asyncio.run(smoke.run_smoke([
        ("AEDCNY_otc", "OTC"),
        ("EURGBP_otc", "OTC"),
    ], 12, 3))
    assert report["targets_tested"] == 2
    assert report["fresh_ticks_received"] == 1
    assert report["failed"] == 1
    assert report["results"][0]["status"] == "NO_FRESH_TICK"
    assert report["results"][1]["status"] == "FRESH_TICK_RECEIVED"


def test_quote_smoke_target_parser_preserves_dynamic_symbols():
    targets = smoke.parse_targets("#AAPL_otc@OTC,SOL-USD_otc@OTC,EURUSD@NORMAL")
    assert targets == [
        ("#AAPL_otc", "OTC"),
        ("SOL-USD_otc", "OTC"),
        ("EURUSD", "NORMAL"),
    ]

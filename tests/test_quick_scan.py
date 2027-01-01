import asyncio

import pytest

from services.quick_scan import run_quick_scan, quick_scan_min_payout


def asset(symbol, market="NORMAL", payout=85):
    return {
        "symbol": symbol,
        "market": market,
        "asset_type": "currency",
        "is_active": True,
        "sdk_model_compatible": True,
        "payout_percent": payout,
        "payout_verified": True,
    }


def qualified_result(signal="BUY"):
    checks = {
        "ema20": {"passed": True},
        "ema50": {"passed": True},
        "rsi14": {"passed": True},
        "williams_fractals": {"passed": True},
    }
    return {
        "status": "SUCCESS",
        "signal": signal,
        "score": 100,
        "qualified": True,
        "signal_ready": True,
        "retrieved_at": "2026-12-31T00:00:00+00:00",
        "strategy": {"checks": checks},
    }


def run(coro):
    return asyncio.run(coro)


def test_quick_scan_checks_both_markets_and_ranks_by_verified_payout():
    catalog = {
        "retrieved_at": "2026-12-31T00:00:00+00:00",
        "assets": [
            asset("EURUSD", "NORMAL", 85),
            asset("GBPUSD_otc", "OTC", 92),
            asset("USDJPY", "NORMAL", 88),
        ],
    }
    calls = []

    async def analyse(symbol, market):
        calls.append((symbol, market))
        return qualified_result()

    result = run(run_quick_scan(catalog, analyse, minimum_payout=80))

    assert set(calls) == {
        ("EURUSD", "NORMAL"),
        ("GBPUSD_otc", "OTC"),
        ("USDJPY", "NORMAL"),
    }
    assert result["assets_scanned"] == 3
    assert result["qualified_count"] == 3
    assert result["qualified"][0]["symbol"] == "GBPUSD_otc"
    assert result["qualified"][0]["market"] == "OTC"
    assert result["orders_placed"] is False
    normal = result["market_stats"]["NORMAL"]
    otc = result["market_stats"]["OTC"]
    assert {
        key: normal[key] for key in ("eligible", "scanned", "qualified")
    } == {"eligible": 2, "scanned": 2, "qualified": 2}
    assert {
        key: otc[key] for key in ("eligible", "scanned", "qualified")
    } == {"eligible": 1, "scanned": 1, "qualified": 1}


def test_quick_scan_never_promotes_wait_or_incomplete_confluence():
    catalog = {"assets": [asset("EURUSD")]}

    async def analyse(**_kwargs):
        result = qualified_result()
        result["signal"] = "WAIT"
        return result

    result = run(run_quick_scan(catalog, analyse))

    assert result["qualified_count"] == 0


def test_quick_scan_requires_all_four_named_checks():
    catalog = {"assets": [asset("EURUSD")]}

    async def analyse(**_kwargs):
        result = qualified_result()
        result["strategy"]["checks"].pop("williams_fractals")
        return result

    result = run(run_quick_scan(catalog, analyse))

    assert result["qualified_count"] == 0


def test_quick_scan_ignores_assets_below_minimum_payout():
    catalog = {"assets": [asset("EURUSD", payout=79)]}
    calls = []

    async def analyse(**kwargs):
        calls.append(kwargs)
        return qualified_result()

    result = run(run_quick_scan(catalog, analyse, minimum_payout=80))

    assert calls == []
    assert result["assets_scanned"] == 0
    assert result["qualified_count"] == 0


def test_quick_scan_records_individual_analysis_errors_and_continues():
    catalog = {"assets": [asset("EURUSD"), asset("GBPUSD", payout=90)]}

    async def analyse(symbol, market):
        if symbol == "EURUSD":
            raise RuntimeError("provider unavailable")
        return qualified_result("SELL")

    result = run(run_quick_scan(catalog, analyse))

    assert result["assets_scanned"] == 2
    assert result["qualified_count"] == 1
    assert result["qualified"][0]["signal"] == "SELL"
    failed = next(item for item in result["results"] if item["symbol"] == "EURUSD")
    assert failed["error"] == "RuntimeError"


@pytest.mark.parametrize("value", [-1, 101, True, 1.5])
def test_quick_scan_rejects_invalid_minimum_payout(value):
    async def analyse(**_kwargs):
        return qualified_result()

    with pytest.raises(ValueError):
        run(run_quick_scan({"assets": []}, analyse, minimum_payout=value))


def test_quick_scan_minimum_payout_defaults_to_70(monkeypatch):
    monkeypatch.delenv("QUICK_SCAN_MIN_PAYOUT", raising=False)
    assert quick_scan_min_payout() == 70



def test_quick_scan_keeps_a_separate_quota_for_normal_and_otc():
    normal_assets = [
        asset(f"NORMAL{i}", "NORMAL", 99 - i)
        for i in range(12)
    ]
    otc_assets = [
        asset(f"OTC{i}_otc", "OTC", 85 - i)
        for i in range(3)
    ]
    catalog = {"assets": normal_assets + otc_assets}
    calls = []

    async def analyse(symbol, market):
        calls.append((symbol, market))
        return qualified_result()

    result = run(
        run_quick_scan(
            catalog,
            analyse,
            minimum_payout=80,
            max_assets=2,
        )
    )

    assert sum(market == "NORMAL" for _, market in calls) == 2
    assert sum(market == "OTC" for _, market in calls) == 2
    assert result["assets_available"] == 15
    assert result["assets_scanned"] == 4


def test_quick_scan_reports_catalogue_and_analysis_rejection_reasons():
    catalog = {
        "assets": [
            asset("EURUSD", "NORMAL", 90),
            {**asset("GBPUSD", "NORMAL", 90), "is_active": False},
            {**asset("USDJPY", "NORMAL", 90), "sdk_model_compatible": False},
            {**asset("AUDUSD", "NORMAL", 60)},
            asset("EURUSD_otc", "OTC", 92),
        ]
    }

    async def analyse(symbol, market):
        if symbol == "EURUSD":
            result = qualified_result()
            result["signal"] = "WAIT"
            return result
        raise RuntimeError("feed unavailable")

    result = run(run_quick_scan(catalog, analyse, minimum_payout=80))

    normal = result["market_stats"]["NORMAL"]
    otc = result["market_stats"]["OTC"]
    assert normal["catalogue"] == 4
    assert normal["active"] == 3
    assert normal["model_compatible"] == 3
    assert normal["eligible"] == 1
    assert normal["scanned"] == 1
    assert normal["strategy_rejections"] == 1
    assert normal["rejected_inactive"] == 1
    assert normal["rejected_model_incompatible"] == 1
    assert normal["rejected_payout_below_minimum"] == 1
    assert otc["catalogue"] == 1
    assert otc["analysis_errors"] == 1


def test_default_scan_includes_all_eligible_assets_without_a_hidden_cap():
    catalog = {
        "assets": [
            asset(f"NORMAL{i}", "NORMAL", 90)
            for i in range(27)
        ] + [
            asset(f"OTC{i}_otc", "OTC", 90)
            for i in range(24)
        ]
    }
    calls = []

    async def analyse(symbol, market):
        calls.append((symbol, market))
        return qualified_result()

    result = run(run_quick_scan(catalog, analyse))

    assert len(calls) == 51
    assert result["assets_available"] == 51
    assert result["assets_scanned"] == 51
    assert result["assets_skipped_by_limit"] == 0
    assert result["market_stats"]["NORMAL"]["scanned"] == 27
    assert result["market_stats"]["OTC"]["scanned"] == 24

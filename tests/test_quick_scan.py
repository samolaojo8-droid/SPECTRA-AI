import asyncio

from services.quick_scan import run_quick_scan


def asset(symbol, market="NORMAL", payout=85, verified=True):
    return {
        "symbol": symbol, "market": market, "asset_type": "currency",
        "is_active": True, "sdk_model_compatible": True,
        "payout_percent": payout, "payout_verified": verified,
        "retrieved_at": "2027-01-01T00:00:00+00:00",
    }


def qualified_result(signal="BUY"):
    checks = {name: {"passed": True} for name in (
        "ema20", "ema50", "rsi14", "williams_fractals"
    )}
    return {
        "status": "SUCCESS", "signal": signal, "score": 100,
        "qualified": True, "signal_ready": True,
        "retrieved_at": "2027-01-01T00:00:00+00:00",
        "strategy": {"checks": checks},
    }


def run(coro):
    return asyncio.run(coro)


def test_scan_includes_low_payout_assets_and_does_not_rank_by_payout():
    catalog = {"retrieved_at": "2027-01-01T00:00:00+00:00", "assets": [
        asset("EURUSD", payout=92), asset("GBPUSD", payout=45),
        asset("USDJPY", payout=0), asset("EURGBP_otc", "OTC", 85),
    ]}
    calls = []

    async def analyse(symbol, market):
        calls.append((symbol, market))
        return qualified_result()

    result = run(run_quick_scan(catalog, analyse, minimum_payout=70))
    assert set(calls) == {
        ("EURUSD", "NORMAL"), ("GBPUSD", "NORMAL"),
        ("USDJPY", "NORMAL"), ("EURGBP_otc", "OTC"),
    }
    assert result["assets_available"] == result["assets_scanned"] == 4
    assert result["qualified_count"] == 4
    assert result["qualified"][0]["symbol"] == "EURUSD"
    assert result["qualified"][1]["symbol"] == "GBPUSD"
    assert result["qualified"][1]["payout_percent"] == 45
    assert result["payout_policy"] == "dynamic_snapshot_context_only_no_fixed_asset_threshold"
    assert result["orders_placed"] is False


def test_unverified_payout_does_not_remove_active_asset_from_research_scan():
    catalog = {"assets": [asset("EURUSD", payout=0, verified=False)]}
    async def analyse(**_kwargs):
        return qualified_result()
    result = run(run_quick_scan(catalog, analyse))
    assert result["assets_scanned"] == 1
    assert result["qualified_count"] == 1
    assert result["qualified"][0]["payout_percent"] is None
    assert result["qualified"][0]["payout_verified"] is False


def test_scan_requires_strict_four_component_confluence():
    catalog = {"assets": [asset("EURUSD")]}
    async def analyse(**_kwargs):
        result = qualified_result()
        result["strategy"]["checks"].pop("williams_fractals")
        return result
    result = run(run_quick_scan(catalog, analyse))
    assert result["qualified_count"] == 0
    assert result["results"][0]["signal"] == "WAIT"


def test_scan_rejects_inactive_and_model_incompatible_assets():
    catalog = {"assets": [
        asset("EURUSD"),
        {**asset("GBPUSD"), "is_active": False},
        {**asset("USDJPY"), "sdk_model_compatible": False},
    ]}
    async def analyse(**_kwargs):
        return qualified_result()
    result = run(run_quick_scan(catalog, analyse))
    assert result["assets_available"] == result["assets_scanned"] == 1
    stats = result["market_stats"]["NORMAL"]
    assert stats["rejected_inactive"] == 1
    assert stats["rejected_model_incompatible"] == 1


def test_scan_keeps_normal_and_otc_quotas_when_limit_is_configured():
    assets = [asset(f"N{i}", payout=99-i) for i in range(5)]
    assets += [asset(f"O{i}_otc", "OTC", payout=40+i) for i in range(3)]
    calls = []
    async def analyse(symbol, market):
        calls.append((symbol, market))
        return qualified_result()
    result = run(run_quick_scan({"assets": assets}, analyse, max_assets=2))
    assert sum(m == "NORMAL" for _, m in calls) == 2
    assert sum(m == "OTC" for _, m in calls) == 2
    assert result["assets_available"] == 8
    assert result["assets_scanned"] == 4
    assert result["assets_skipped_by_limit"] == 4


def test_scan_records_per_asset_errors_and_continues():
    async def analyse(symbol, market):
        if symbol == "EURUSD":
            raise RuntimeError("not exposed")
        return qualified_result("SELL")
    result = run(run_quick_scan({"assets": [
        asset("EURUSD"), asset("GBPUSD", payout=35)
    ]}, analyse))
    assert result["assets_scanned"] == 2
    assert result["qualified_count"] == 1
    failed = next(row for row in result["results"] if row["symbol"] == "EURUSD")
    assert failed["error"] == "RuntimeError"
    assert failed["rejection_reason"] == "analysis_error"


def test_default_scan_has_no_hidden_asset_cap():
    assets = [asset(f"N{i}") for i in range(27)]
    assets += [asset(f"O{i}_otc", "OTC") for i in range(24)]
    calls = []
    async def analyse(symbol, market):
        calls.append((symbol, market))
        return qualified_result()
    result = run(run_quick_scan({"assets": assets}, analyse))
    assert len(calls) == result["assets_available"] == result["assets_scanned"] == 51
    assert result["assets_skipped_by_limit"] == 0

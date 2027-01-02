import json

import pytest

from research.trade_outcome_autopsy import analyze_trade_records, read_jsonl, read_trade_records


def make_record(outcome, index, *, regime="TRENDING_UP", verified=False):
    return {
        "trade_id": f"T{index}",
        "strategy_family": "four_indicator",
        "symbol": "EURUSD",
        "market": "NORMAL",
        "direction": "BUY",
        "outcome": outcome,
        "platform_settlement_verified": verified,
        "diagnostics": {
            "available": True,
            "regime": regime,
            "rsi14": 58.0,
            "adx14": 27.0,
            "ema_separation_atr": 0.42,
            "price_distance_ema20_atr": 0.35,
            "signal_candle_body_fraction": 0.7,
            "strategy_checks": {
                "ema20": {"passed": True},
                "ema50": {"passed": True},
                "rsi14": {"passed": True},
                "williams_fractals": {"passed": True},
            },
        },
    }


def test_reviews_every_win_and_loss_and_keeps_strategy_unchanged():
    rows = [make_record("WIN", i, verified=True) for i in range(12)]
    rows += [make_record("LOSS", i + 12) for i in range(8)]
    rows += [make_record("PUSH", 20), make_record("UNKNOWN", 21)]

    report = analyze_trade_records(rows, minimum_group_sample=5)

    assert report["summary"]["wins"] == 12
    assert report["summary"]["losses"] == 8
    assert report["summary"]["pushes"] == 1
    assert report["summary"]["unknown_outcomes"] == 1
    assert report["summary"]["platform_verified_records"] == 12
    assert report["summary"]["decisive_trades"] == 20
    assert "Winning trade" in " ".join(report["individual_reviews"][0]["review"])
    assert "Losing trade" in " ".join(report["individual_reviews"][12]["review"])
    assert report["strategy_changed"] is False
    assert report["trading_enabled"] is False
    assert report["orders_placed"] is False


def test_small_groups_are_suppressed_and_unknowns_not_in_win_rate():
    rows = [make_record("WIN", 1), make_record("LOSS", 2), make_record("UNKNOWN", 3)]
    report = analyze_trade_records(rows, minimum_group_sample=10)

    assert report["summary"]["decisive_trades"] == 2
    assert report["summary"]["win_rate_percent"] == 50.0
    assert report["breakdowns"]["strategy_family"] == {}


def test_three_ema_and_ema_family_normalization():
    rows = [
        {**make_record("WIN", 1), "strategy_family": "three_ema"},
        {**make_record("LOSS", 2), "strategy_family": "ema"},
        {**make_record("WIN", 3), "strategy": {"name": "original_four_indicator_confluence"}},
    ]
    report = analyze_trade_records(rows, minimum_group_sample=1)

    assert report["individual_reviews"][0]["strategy_family"] == "three_ema"
    assert report["individual_reviews"][1]["strategy_family"] == "ema"
    assert report["individual_reviews"][2]["strategy_family"] == "four_indicator"


def test_missing_diagnostics_are_reported_without_inventing_causes():
    report = analyze_trade_records([{"outcome": "LOSS"}])
    review = " ".join(report["individual_reviews"][0]["review"])
    assert "No complete point-in-time" in review
    assert "compare these conditions" in review


def test_jsonl_reader_rejects_invalid_json(tmp_path):
    path = tmp_path / "trades.jsonl"
    path.write_text('{"outcome":"WIN"}\nnot-json\n', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        read_jsonl(path)



def test_reconciliation_json_is_directly_consumable_by_autopsy(tmp_path):
    path = tmp_path / "reconciliation.json"
    record = make_record("WIN", 1, verified=True)
    path.write_text(json.dumps({
        "report_type": "DEMO_CLOSED_DEAL_TO_SIGNAL_RECONCILIATION",
        "autopsy_input_records": [record],
    }), encoding="utf-8")

    rows = read_trade_records(path)
    report = analyze_trade_records(rows)

    assert len(rows) == 1
    assert report["summary"]["wins"] == 1
    assert report["summary"]["platform_verified_records"] == 1

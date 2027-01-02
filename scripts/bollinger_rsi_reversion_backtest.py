"""Research-only Bollinger/RSI mean-reversion strategy with ADX range filter.

Signals are evaluated only after a candle closes. Entries use the next candle
open; 1m/2m/3m outcomes use the corresponding future candle close. No orders.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from engine.indicators import IndicatorEngine
from scripts.baseline_backtest import validate_history

WARMUP = 100
EXPIRIES = (1, 2, 3)
PAYOUTS = (70, 80, 90, 95)
SPLIT_RATIO = 0.70
ADX_MAX = 25.0
RSI_LONG_PREVIOUS_MAX = 40.0
RSI_SHORT_PREVIOUS_MIN = 60.0


def classify(direction: str, entry: float, exit_price: float) -> str:
    if exit_price == entry:
        return "PUSH"
    won = exit_price > entry if direction == "BUY" else exit_price < entry
    return "WIN" if won else "LOSS"


def calculate_signals(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Create causal re-entry signals; all inputs end at the signal candle."""
    if len(rows) < WARMUP + 4:
        return []
    frame = pd.DataFrame(rows)
    close = frame["close"].astype(float)
    lower, _, upper = IndicatorEngine.calculate_bollinger_bands(
        close, period=20, deviations=2.0
    )
    rsi = IndicatorEngine.calculate_rsi(close, 14)
    adx = IndicatorEngine.calculate_adx(frame, 14)

    signals = []
    for i in range(WARMUP, len(rows) - max(EXPIRIES)):
        values = (lower.iloc[i - 1], lower.iloc[i], upper.iloc[i - 1],
                  upper.iloc[i], rsi.iloc[i - 1], rsi.iloc[i],
                  adx.iloc[i])
        if not all(np.isfinite(float(v)) for v in values):
            continue

        long_setup = (
            close.iloc[i - 1] <= lower.iloc[i - 1]
            and close.iloc[i] > lower.iloc[i]
            and rsi.iloc[i - 1] <= RSI_LONG_PREVIOUS_MAX
            and rsi.iloc[i] > rsi.iloc[i - 1]
            and adx.iloc[i] <= ADX_MAX
        )
        short_setup = (
            close.iloc[i - 1] >= upper.iloc[i - 1]
            and close.iloc[i] < upper.iloc[i]
            and rsi.iloc[i - 1] >= RSI_SHORT_PREVIOUS_MIN
            and rsi.iloc[i] < rsi.iloc[i - 1]
            and adx.iloc[i] <= ADX_MAX
        )
        if long_setup or short_setup:
            signals.append({
                "signal_index": i,
                "signal_time": int(rows[i]["time"]),
                "direction": "BUY" if long_setup else "SELL",
                "rsi": round(float(rsi.iloc[i]), 4),
                "adx": round(float(adx.iloc[i]), 4),
            })
    return signals


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    decisive = wins + losses
    payout_results = {}
    for payout in PAYOUTS:
        net = wins * payout - losses * 100
        payout_results[str(payout)] = {
            "hypothetical_roi_percent": round(100 * net / (decisive * 100), 4)
            if decisive else None
        }
    return {
        "signals": len(trades), "wins": wins, "losses": losses,
        "pushes": pushes, "decisive": decisive,
        "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4)
        if decisive else None,
        "break_even_payout_percent": round(100 * losses / wins, 4)
        if wins else None,
        "hypothetical_roi_by_payout_percent": payout_results,
    }


def evaluate_period(
    rows: list[dict[str, Any]], signals: list[dict[str, Any]],
    start_index: int, end_index: int,
) -> dict[str, Any]:
    eligible = [
        s for s in signals
        if s["signal_index"] >= max(start_index, WARMUP)
        and s["signal_index"] + max(EXPIRIES) < end_index
    ]
    expiry_reports = {}
    for expiry in EXPIRIES:
        trades = []
        for signal in eligible:
            i = signal["signal_index"]
            entry = float(rows[i + 1]["open"])
            exit_price = float(rows[i + expiry]["close"])
            trades.append({
                **signal, "entry_price": entry, "exit_price": exit_price,
                "outcome": classify(signal["direction"], entry, exit_price),
            })
        expiry_reports[str(expiry)] = summarize(trades)
    return {
        "paired_signal_count": len(eligible),
        "expiration_results_minutes": expiry_reports,
        "first_signal_timestamp": eligible[0]["signal_time"] if eligible else None,
        "last_signal_timestamp": eligible[-1]["signal_time"] if eligible else None,
    }


def evaluate_asset(payload: dict[str, Any], minimum_candles: int = 1000) -> dict[str, Any]:
    rows = validate_history(payload)
    if len(rows) < minimum_candles:
        raise ValueError(
            f"History has {len(rows)} candles; at least {minimum_candles} are required."
        )
    split = int(len(rows) * SPLIT_RATIO)
    signals = calculate_signals(rows)
    development = evaluate_period(rows, signals, WARMUP, split)
    holdout = evaluate_period(rows, signals, split, len(rows))
    return {
        "symbol": payload.get("symbol", "UNKNOWN"),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "total_candles": len(rows),
        "split_timestamp": rows[split]["time"],
        "development": development,
        "unseen_holdout": holdout,
    }


def aggregate(assets: list[dict[str, Any]], period: str) -> dict[str, Any]:
    result = {
        "paired_signal_count": sum(a[period]["paired_signal_count"] for a in assets),
        "expiration_results_minutes": {},
    }
    for expiry in EXPIRIES:
        summaries = [a[period]["expiration_results_minutes"][str(expiry)] for a in assets]
        wins = sum(s["wins"] for s in summaries)
        losses = sum(s["losses"] for s in summaries)
        pushes = sum(s["pushes"] for s in summaries)
        result["expiration_results_minutes"][str(expiry)] = summarize(
            [{"outcome": outcome} for outcome, count in
             (("WIN", wins), ("LOSS", losses), ("PUSH", pushes))
             for _ in range(count)]
        )
    return result


def run_directory(input_dir: Path, minimum_candles: int = 1000) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            assets.append(evaluate_asset(payload, minimum_candles))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    return {
        "application": "SPECTRA-AI",
        "experiment": "bollinger_rsi_mean_reversion_with_adx_range_filter",
        "assets_processed": len(assets), "assets_rejected": len(rejected),
        "total_candles": sum(a["total_candles"] for a in assets),
        "minimum_candles_required": minimum_candles,
        "candle_count_by_asset": {
            f"{a['market']}:{a['symbol']}": a["total_candles"] for a in assets
        },
        "development": aggregate(assets, "development"),
        "unseen_holdout": aggregate(assets, "unseen_holdout"),
        "asset_results": assets, "rejected_assets": rejected,
        "fixed_parameters": {
            "chart_timeframe": "1m", "bollinger_period": 20,
            "bollinger_standard_deviations": 2.0, "rsi_period": 14,
            "previous_rsi_buy_max": RSI_LONG_PREVIOUS_MAX,
            "previous_rsi_sell_min": RSI_SHORT_PREVIOUS_MIN,
            "adx_period": 14, "maximum_adx_for_range": ADX_MAX,
            "expirations_minutes": list(EXPIRIES),
            "entry": "next 1m candle open after signal candle closes",
        },
        "holdout_used_for_tuning": False,
        "research_only": True, "trading_enabled": False, "orders_placed": False,
        "limitations": (
            "Exploratory candidate only. No intrabar path, execution latency, "
            "slippage, fees, or historical payout is modeled. Signals can overlap "
            "and cross-asset outcomes are correlated. Do not promote based on "
            "development results; the chronological holdout is for evaluation only."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/bollinger-rsi-reversion/report.json")
    parser.add_argument("--minimum-candles", type=int, default=1000)
    args = parser.parse_args()
    if args.minimum_candles < 400:
        parser.error("--minimum-candles must be at least 400.")
    report = run_directory(Path(args.input_dir), args.minimum_candles)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Assets processed: {report['assets_processed']} | rejected: {report['assets_rejected']}")
    print(f"Total candles: {report['total_candles']} | minimum per asset: {report['minimum_candles_required']}")
    print(f"Development paired signals: {report['development']['paired_signal_count']}")
    print(f"Unseen holdout paired signals: {report['unseen_holdout']['paired_signal_count']}")
    for expiry, metrics in report["unseen_holdout"]["expiration_results_minutes"].items():
        print(f"Holdout {expiry}m: {metrics['signals']} signals | "
              f"W/L/P {metrics['wins']}/{metrics['losses']}/{metrics['pushes']} | "
              f"win rate {metrics['win_rate_excluding_pushes_percent']}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

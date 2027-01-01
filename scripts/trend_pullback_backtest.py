"""Research-only trend-pullback continuation backtest with paired 1m/2m/3m expiries.

Signal rules are fixed before evaluation:
- EMA20 > EMA50 (bullish) or EMA20 < EMA50 (bearish).
- A pullback candle two bars before the signal touches EMA20 and closes
  back on the trend side of EMA20.
- RSI(14) crosses 50 in the trend direction on the signal candle.
- The pullback candle forms a standard five-candle Williams fractal,
  confirmed by the two completed candles that follow it.
- Entry is modeled at the next 1m candle open; expiry at the close of
  the 1st, 2nd, or 3rd 1m candle.
No production strategy or order path is imported or modified.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WARMUP = 60
EXPIRATIONS = (1, 2, 3)
PAYOUTS = (70, 80, 90, 95)


def validate_history(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("timeframe") != "1m":
        raise ValueError("Input must contain 1-minute candle history.")
    rows = payload.get("candles")
    if not isinstance(rows, list) or len(rows) < WARMUP + 4:
        raise ValueError("At least 64 candles are required.")
    normalized = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Candle is missing required fields.")
        ts_key = "time" if "time" in row else "timestamp"
        if ts_key not in row or any(k not in row for k in ("open", "high", "low", "close")):
            raise ValueError("Candle is missing required fields.")
        item = {}
        for key in ("open", "high", "low", "close"):
            try:
                value = float(row[key])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Candle contains a non-numeric field.") from exc
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Candle prices must be finite and positive.")
            item[key] = value
        try:
            timestamp = int(float(row[ts_key]))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Candle timestamp is invalid.") from exc
        if timestamp <= 0 or timestamp % 60:
            raise ValueError("Candle timestamps must align to one-minute boundaries.")
        item["time"] = timestamp
        if item["high"] < max(item["open"], item["close"], item["low"]):
            raise ValueError("Invalid candle high.")
        if item["low"] > min(item["open"], item["close"], item["high"]):
            raise ValueError("Invalid candle low.")
        normalized.append(item)
    times = [r["time"] for r in normalized]
    if times != sorted(times) or len(times) != len(set(times)):
        raise ValueError("Candle timestamps must be unique and ascending.")
    if any(b - a != 60 for a, b in zip(times, times[1:])):
        raise ValueError("Gapped history is not eligible.")
    return normalized


def calculate_signals(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    df = pd.DataFrame(candles)
    close = df["close"]
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rsi = 100 - 100 / (1 + avg_gain / avg_loss.replace(0, np.nan))
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss > 0), 0)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss == 0), 50)

    signals = []
    # i-2 is the pullback/fractal candle; i-1 and i confirm the fractal.
    # All indicators are calculated on the prefix ending at i (no future bars).
    for i in range(WARMUP, len(df) - 3):
        j = i - 2
        bullish = ema20.iloc[i] > ema50.iloc[i] and close.iloc[i] > ema20.iloc[i]
        bearish = ema20.iloc[i] < ema50.iloc[i] and close.iloc[i] < ema20.iloc[i]
        if not (bullish or bearish):
            continue
        prior_rsi, current_rsi = rsi.iloc[i - 1], rsi.iloc[i]
        if not (np.isfinite(prior_rsi) and np.isfinite(current_rsi)):
            continue
        if bullish:
            pullback = df["low"].iloc[j] <= ema20.iloc[j] and close.iloc[j] >= ema20.iloc[j]
            fractal = (
                df["low"].iloc[j] < df["low"].iloc[j - 1]
                and df["low"].iloc[j] < df["low"].iloc[j - 2]
                and df["low"].iloc[j] < df["low"].iloc[j + 1]
                and df["low"].iloc[j] < df["low"].iloc[j + 2]
            )
            momentum = prior_rsi <= 50 < current_rsi
            direction = "BUY"
        else:
            pullback = df["high"].iloc[j] >= ema20.iloc[j] and close.iloc[j] <= ema20.iloc[j]
            fractal = (
                df["high"].iloc[j] > df["high"].iloc[j - 1]
                and df["high"].iloc[j] > df["high"].iloc[j - 2]
                and df["high"].iloc[j] > df["high"].iloc[j + 1]
                and df["high"].iloc[j] > df["high"].iloc[j + 2]
            )
            momentum = prior_rsi >= 50 > current_rsi
            direction = "SELL"
        if pullback and fractal and momentum:
            signals.append({
                "signal_index": i,
                "signal_time": int(df["time"].iloc[i]),
                "direction": direction,
                "pullback_index": j,
                "fractal_confirmed_at": int(df["time"].iloc[i]),
            })
    return signals


def classify(direction: str, entry: float, expiry: float) -> str:
    if expiry == entry:
        return "PUSH"
    won = expiry > entry if direction == "BUY" else expiry < entry
    return "WIN" if won else "LOSS"


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    decisive = wins + losses
    payouts = {}
    for payout in PAYOUTS:
        net = wins * payout - losses * 100
        payouts[str(payout)] = {
            "hypothetical_net_units": net,
            "hypothetical_roi_percent": round(net / decisive, 4) if decisive else None,
        }
    return {
        "signals": len(trades), "wins": wins, "losses": losses, "pushes": pushes,
        "decisive_trades": decisive,
        "win_rate_excluding_pushes_percent": round(100 * wins / decisive, 4) if decisive else None,
        "break_even_payout_percent": round(100 * losses / wins, 4) if wins else None,
        "hypothetical_payout_scenarios": payouts,
    }


def evaluate_history(payload: dict[str, Any]) -> dict[str, Any]:
    candles = validate_history(payload)
    signals = calculate_signals(candles)
    by_expiry = {}
    for bars in EXPIRATIONS:
        trades = []
        for signal in signals:
            i = signal["signal_index"]
            if i + bars >= len(candles):
                continue
            entry_bar = candles[i + 1]
            expiry_bar = candles[i + bars]
            trades.append({
                **signal,
                "expiration_seconds": bars * 60,
                "entry_time": entry_bar["time"],
                "expiry_time": expiry_bar["time"],
                "entry_price": entry_bar["open"],
                "expiry_price": expiry_bar["close"],
                "outcome": classify(signal["direction"], entry_bar["open"], expiry_bar["close"]),
            })
        by_expiry[str(bars * 60)] = {"summary": summarize(trades), "trades": trades}
    paired = {}
    common = set.intersection(*[
        {t["signal_time"] for t in by_expiry[str(seconds)]["trades"]}
        for seconds in (60, 120, 180)
    ]) if all(by_expiry[str(s)]["trades"] for s in (60, 120, 180)) else set()
    for seconds in (60, 120, 180):
        paired[str(seconds)] = summarize([
            t for t in by_expiry[str(seconds)]["trades"] if t["signal_time"] in common
        ])
    return {
        "symbol": payload.get("symbol", "UNKNOWN"),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "timeframe": "1m",
        "history_candles": len(candles),
        "raw_candidate_signals": len(signals),
        "paired_signal_count_all_expiries": len(common),
        "expiration_results": by_expiry,
        "paired_expiration_results": paired,
        "same_signal_timestamps_for_paired_results": True,
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def run_directory(input_dir: Path) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            assets.append(evaluate_history(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    def aggregate(expiry: str) -> dict[str, Any]:
        rows = [a["paired_expiration_results"][expiry] for a in assets]
        trades = [t for a in assets for t in a["expiration_results"][expiry]["trades"]
                  if t["signal_time"] in {
                      x["signal_time"] for x in a["expiration_results"]["180"]["trades"]
                  } and t["signal_time"] in {
                      x["signal_time"] for x in a["expiration_results"]["120"]["trades"]
                  }]
        return summarize(trades)
    return {
        "application": "SPECTRA-AI",
        "experiment": "separate_trend_pullback_continuation_candidate_paired_1m_2m_3m",
        "strategy": "EMA20_EMA50_EMA20_PULLBACK_RSI14_CROSS_50_CONFIRMED_WILLIAMS_FRACTAL",
        "fixed_rules": {
            "trend": "EMA20 above EMA50 for BUY; below for SELL; signal close remains beyond EMA20",
            "pullback": "two bars before signal, low touches EMA20 and closes at/above it for BUY; high touches EMA20 and closes at/below it for SELL",
            "momentum": "RSI14 crosses 50 in trend direction on signal candle",
            "structure": "pullback candle is a standard five-candle Williams fractal confirmed by the two following closed candles",
            "entry": "next 1m candle open",
            "expirations": [60, 120, 180],
        },
        "assets_processed": len(assets), "assets_rejected": len(rejected),
        "paired_signal_count_all_expiries": sum(a["paired_signal_count_all_expiries"] for a in assets),
        "aggregate_paired_results": {s: aggregate(s) for s in ("60", "120", "180")},
        "asset_results": assets, "rejected_assets": rejected,
        "historical_payout_used": False, "payout_scenarios_are_hypothetical": True,
        "research_only": True, "trading_enabled": False, "orders_placed": False,
        "warning": (
            "Exploratory screening only. 500 candles per asset is a short sample; "
            "signals and cross-asset outcomes are correlated. Candle-open/close outcomes "
            "approximate platform timing and omit intrabar paths, latency, slippage, fees, "
            "and historical payout. This is not evidence of a durable edge. Parameters "
            "are fixed for this first pass and must not be tuned on this same sample."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/trend-pullback/report.json")
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Assets processed: {report['assets_processed']} | rejected: {report['assets_rejected']}")
    print(f"Paired signals (all expiries): {report['paired_signal_count_all_expiries']}")
    for seconds, result in report["aggregate_paired_results"].items():
        print(f"{int(seconds)//60}m expiry: {result['signals']} signals | W/L/P {result['wins']}/{result['losses']}/{result['pushes']} | win rate {result['win_rate_excluding_pushes_percent']}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

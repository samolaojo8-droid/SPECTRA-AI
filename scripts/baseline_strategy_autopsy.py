"""Read-only autopsy of the unchanged production four-indicator baseline.

Uses only completed candles through signal time. Entry is the next 1m candle
open and the 1m close is a directional close-to-close proxy, not broker settlement.
No thresholds are tuned and no strategy parameters are changed.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

# Support direct execution from scripts/ as well as pytest/module imports.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine

WARMUP = 100
SPLIT = 0.70


def validate(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("timeframe") != "1m":
        raise ValueError("Input must contain 1-minute candles.")
    source = payload.get("candles")
    if not isinstance(source, list) or len(source) < WARMUP + 2:
        raise ValueError("At least 102 candles are required.")
    rows = []
    for raw in source:
        if not isinstance(raw, dict):
            raise ValueError("Invalid candle row.")
        time_key = "time" if "time" in raw else "timestamp"
        try:
            row = {k: float(raw[k]) for k in ("open", "high", "low", "close")}
            row["time"] = int(float(raw[time_key]))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Invalid candle fields.") from exc
        if row["time"] <= 0 or row["time"] % 60:
            raise ValueError("Timestamps must align to minute boundaries.")
        if not all(math.isfinite(row[k]) and row[k] > 0 for k in ("open", "high", "low", "close")):
            raise ValueError("OHLC prices must be finite and positive.")
        if row["high"] < max(row["open"], row["close"], row["low"]) or row["low"] > min(row["open"], row["close"], row["high"]):
            raise ValueError("Invalid OHLC relationship.")
        rows.append(row)
    times = [r["time"] for r in rows]
    if times != sorted(times) or len(times) != len(set(times)):
        raise ValueError("Timestamps must be unique and ascending.")
    if any(b - a != 60 for a, b in zip(times, times[1:])):
        raise ValueError("Gapped history is not eligible.")
    return rows


def _features(prefix: list[dict[str, Any]], indicators: dict[str, Any]) -> dict[str, Any]:
    frame = pd.DataFrame(prefix)
    close = frame.close
    high, low = frame.high, frame.low
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    atr_now = float(atr.iloc[-1])
    ema20, ema50 = float(indicators["ema20"]), float(indicators["ema50"])
    price = float(indicators["price"])
    rsi = float(indicators["rsi"])
    adx_series = IndicatorEngine.calculate_adx(frame, 14)
    adx = float(adx_series.iloc[-1]) if pd.notna(adx_series.iloc[-1]) else None
    latest_fractals = []
    for j in range(2, len(frame) - 2):
        if (high.iloc[j] > high.iloc[j-1] and high.iloc[j] > high.iloc[j-2]
                and high.iloc[j] > high.iloc[j+1] and high.iloc[j] > high.iloc[j+2]):
            latest_fractals.append(("UPPER", j, float(high.iloc[j])))
        if (low.iloc[j] < low.iloc[j-1] and low.iloc[j] < low.iloc[j-2]
                and low.iloc[j] < low.iloc[j+1] and low.iloc[j] < low.iloc[j+2]):
            latest_fractals.append(("LOWER", j, float(low.iloc[j])))
    upper = [x for x in latest_fractals if x[0] == "UPPER"]
    lower = [x for x in latest_fractals if x[0] == "LOWER"]
    latest = frame.iloc[-1]
    candle_range = float(latest.high - latest.low)
    body = abs(float(latest.close - latest.open))
    median_range = float((high - low).shift(1).rolling(20, min_periods=20).median().iloc[-1])
    efficiency = None
    moves = close.diff().abs()
    denominator = float(moves.rolling(5, min_periods=5).sum().iloc[-1])
    if denominator > 0:
        efficiency = abs(float(close.iloc[-1] - close.iloc[-6])) / denominator
    return {
        "ema20": ema20, "ema50": ema50, "rsi14": rsi, "adx14": adx,
        "atr14": atr_now,
        "ema_separation_atr": abs(ema20 - ema50) / atr_now if atr_now else None,
        "price_distance_ema20_atr": (price - ema20) / atr_now if atr_now else None,
        "price_distance_ema50_atr": (price - ema50) / atr_now if atr_now else None,
        "ema_stack_direction": "BULLISH" if price > ema20 > ema50 else "BEARISH" if price < ema20 < ema50 else "UNALIGNED",
        "latest_upper_fractal_age_bars": len(frame) - 1 - upper[-1][1] if upper else None,
        "latest_lower_fractal_age_bars": len(frame) - 1 - lower[-1][1] if lower else None,
        "latest_upper_fractal_distance_atr": (upper[-1][2] - price) / atr_now if upper and atr_now else None,
        "latest_lower_fractal_distance_atr": (price - lower[-1][2]) / atr_now if lower and atr_now else None,
        "signal_candle_body_fraction": body / candle_range if candle_range else None,
        "signal_candle_range_atr": candle_range / atr_now if atr_now else None,
        "signal_candle_direction": "BULLISH" if latest.close > latest.open else "BEARISH" if latest.close < latest.open else "DOJI",
        "range_vs_prior20_median": candle_range / median_range if median_range > 0 else None,
        "directional_efficiency5": efficiency,
    }


def _precompute_feature_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Calculate all descriptive features once per candle (linear-time pipeline)."""
    high, low, close, open_ = frame.high, frame.low, frame.close, frame.open
    previous_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    atr = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    adx = IndicatorEngine.calculate_adx(frame, 14)
    candle_range = high - low
    prior_median_range = candle_range.shift(1).rolling(20, min_periods=20).median()
    move_sum = close.diff().abs().rolling(5, min_periods=5).sum()
    efficiency = (close - close.shift(5)).abs() / move_sum.replace(0, np.nan)

    index = pd.Series(np.arange(len(frame), dtype=float), index=frame.index)
    upper = (
        (high > high.shift(1)) & (high > high.shift(2))
        & (high > high.shift(-1)) & (high > high.shift(-2))
    )
    lower = (
        (low < low.shift(1)) & (low < low.shift(2))
        & (low < low.shift(-1)) & (low < low.shift(-2))
    )
    # A fractal at j becomes available only at j+2. Shift by two before
    # forward-filling so each signal sees only already-confirmed structures.
    upper_index = index.where(upper).shift(2).ffill()
    lower_index = index.where(lower).shift(2).ffill()
    upper_price = high.where(upper).shift(2).ffill()
    lower_price = low.where(lower).shift(2).ffill()

    rows = []
    for i in range(len(frame)):
        a = float(atr.iloc[i]) if pd.notna(atr.iloc[i]) else 0.0
        r = float(candle_range.iloc[i])
        body = abs(float(close.iloc[i] - open_.iloc[i]))
        ui = upper_index.iloc[i]
        li = lower_index.iloc[i]
        up = float(upper_price.iloc[i]) if pd.notna(upper_price.iloc[i]) else None
        lp = float(lower_price.iloc[i]) if pd.notna(lower_price.iloc[i]) else None
        rows.append({
            "adx14": float(adx.iloc[i]) if pd.notna(adx.iloc[i]) else None,
            "atr14": a if a > 0 else None,
            "ema_separation_atr": None,
            "price_distance_ema20_atr": None,
            "price_distance_ema50_atr": None,
            "latest_upper_fractal_age_bars": int(i - ui) if pd.notna(ui) else None,
            "latest_lower_fractal_age_bars": int(i - li) if pd.notna(li) else None,
            "latest_upper_fractal_distance_atr": (up - float(close.iloc[i])) / a if up is not None and a > 0 else None,
            "latest_lower_fractal_distance_atr": (float(close.iloc[i]) - lp) / a if lp is not None and a > 0 else None,
            "signal_candle_body_fraction": body / r if r > 0 else None,
            "signal_candle_range_atr": r / a if a > 0 else None,
            "signal_candle_direction": "BULLISH" if close.iloc[i] > open_.iloc[i] else "BEARISH" if close.iloc[i] < open_.iloc[i] else "DOJI",
            "range_vs_prior20_median": r / float(prior_median_range.iloc[i]) if pd.notna(prior_median_range.iloc[i]) and prior_median_range.iloc[i] > 0 else None,
            "directional_efficiency5": float(efficiency.iloc[i]) if pd.notna(efficiency.iloc[i]) else None,
        })
    return rows


def _band(value: Any, edges: tuple[float, ...], labels: tuple[str, ...]) -> str:
    if value is None or not math.isfinite(float(value)):
        return "UNKNOWN"
    for edge, label in zip(edges, labels):
        if float(value) < edge:
            return label
    return labels[-1]


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    wins = sum(t["outcome"] == "WIN" for t in trades)
    losses = sum(t["outcome"] == "LOSS" for t in trades)
    pushes = sum(t["outcome"] == "PUSH" for t in trades)
    n = wins + losses
    rate = wins / n if n else None
    interval = None
    if n:
        z = 1.959963984540054
        d = 1 + z*z/n
        center = (rate + z*z/(2*n))/d
        margin = z*math.sqrt(rate*(1-rate)/n + z*z/(4*n*n))/d
        interval = [round(100*(center-margin), 4), round(100*(center+margin), 4)]
    return {
        "signals": len(trades), "wins": wins, "losses": losses, "pushes": pushes,
        "decisive": n, "win_rate_percent": round(100*rate, 4) if rate is not None else None,
        "wilson_95_percent_descriptive": interval,
        "break_even_payout_percent": round(100*losses/wins, 4) if wins else None,
    }


def breakdown(trades: list[dict[str, Any]], key: str) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        groups[str(trade.get(key, "UNKNOWN"))].append(trade)
    return {name: summarize(group) for name, group in sorted(groups.items())}


def evaluate_asset(payload: dict[str, Any]) -> dict[str, Any]:
    rows = validate(payload)
    split = int(len(rows) * SPLIT)
    records = []
    # EMA and RSI are causal recursive/rolling series: calculating them once
    # over the full chronological array does not introduce future influence.
    frame = pd.DataFrame(rows)
    ema20_series = IndicatorEngine.calculate_ema(frame["close"], 20)
    ema50_series = IndicatorEngine.calculate_ema(frame["close"], 50)
    rsi_series = IndicatorEngine.calculate_rsi(frame["close"], 14)
    feature_rows = _precompute_feature_rows(frame)
    for i in range(WARMUP - 1, len(rows) - 1):
        price = float(rows[i]["close"])
        ema20, ema50, rsi = (
            float(ema20_series.iloc[i]), float(ema50_series.iloc[i]),
            float(rsi_series.iloc[i])
        )
        if not all(math.isfinite(v) for v in (ema20, ema50, rsi)):
            continue
        # These are necessary production conditions. Only invoke the full
        # fractal-structure evaluator when EMA stack and RSI can qualify.
        if price > ema20 > ema50:
            direction, rsi_ok = "BUY", 52 <= rsi <= 65
        elif price < ema20 < ema50:
            direction, rsi_ok = "SELL", 35 <= rsi <= 48
        else:
            continue
        if not rsi_ok:
            continue
        prefix = rows[:i+1]
        indicators = {"price": price, "ema20": ema20, "ema50": ema50, "rsi": rsi}
        strategy = StrategyEngine.analyze(prefix, indicators)
        if strategy.get("signal") != direction or strategy.get("score") != 100:
            continue
        entry, expiry = rows[i+1]["open"], rows[i+1]["close"]
        direction = strategy["signal"]
        outcome = "PUSH" if expiry == entry else (
            "WIN" if (expiry > entry if direction == "BUY" else expiry < entry) else "LOSS"
        )
        features = dict(feature_rows[i])
        features.update({
            "ema_separation_atr": abs(ema20 - ema50) / features["atr14"] if features["atr14"] else None,
            "price_distance_ema20_atr": (price - ema20) / features["atr14"] if features["atr14"] else None,
            "price_distance_ema50_atr": (price - ema50) / features["atr14"] if features["atr14"] else None,
            "ema_stack_direction": "BULLISH" if price > ema20 > ema50 else "BEARISH",
            "ema20": ema20, "ema50": ema50, "rsi14": rsi,
        })
        records.append({
            "symbol": str(payload.get("symbol", "UNKNOWN")),
            "market": str(payload.get("market", "UNKNOWN")).upper(),
            "signal_index": i, "signal_time": rows[i]["time"],
            "entry_time": rows[i+1]["time"], "direction": direction,
            "entry_price": entry, "expiry_close_proxy": expiry,
            "outcome": outcome, **features,
        })
    development = [r for r in records if r["signal_index"] + 1 < split]
    # Exclude the signal immediately before the split: its next-bar outcome
    # would otherwise consume the first holdout candle.
    holdout = [r for r in records if r["signal_index"] >= split]
    return {
        "symbol": str(payload.get("symbol", "UNKNOWN")),
        "market": str(payload.get("market", "UNKNOWN")).upper(),
        "candles": len(rows), "split_index": split,
        "split_timestamp": rows[split]["time"],
        "development": summarize(development), "unseen_holdout": summarize(holdout),
        "holdout_breakdowns": {
            "outcome_by_market": breakdown(holdout, "market"),
            "outcome_by_direction": breakdown(holdout, "direction"),
            "outcome_by_rsi_band": breakdown([
                {**r, "rsi_band": _band(r["rsi14"], (40, 50, 60), ("<40", "40-49.99", "50-59.99", ">=60"))}
                for r in holdout
            ], "rsi_band"),
            "outcome_by_adx_band": breakdown([
                {**r, "adx_band": _band(r["adx14"], (15, 20, 25, 35), ("<15", "15-19.99", "20-24.99", "25-34.99", ">=35"))}
                for r in holdout
            ], "adx_band"),
            "outcome_by_ema_separation_atr": breakdown([
                {**r, "ema_separation_band": _band(r["ema_separation_atr"], (0.1, 0.25, 0.5), ("<0.1", "0.1-0.249", "0.25-0.499", ">=0.5"))}
                for r in holdout
            ], "ema_separation_band"),
            "outcome_by_ema20_distance_atr": breakdown([
                {**r, "ema20_distance_band": _band(abs(r["price_distance_ema20_atr"]) if r["price_distance_ema20_atr"] is not None else None, (0.25, 0.5, 1.0), ("<0.25", "0.25-0.499", "0.5-0.999", ">=1.0"))}
                for r in holdout
            ], "ema20_distance_band"),
            "outcome_by_fractal_age": breakdown([
                {**r, "fractal_age_band": _band(min([v for v in (r["latest_upper_fractal_age_bars"], r["latest_lower_fractal_age_bars"]) if v is not None], default=None), (3, 6, 10), ("<3", "3-5", "6-9", ">=10"))}
                for r in holdout
            ], "fractal_age_band"),
            "outcome_by_candle_body_fraction": breakdown([
                {**r, "body_band": _band(r["signal_candle_body_fraction"], (0.25, 0.5, 0.75), ("<0.25", "0.25-0.499", "0.5-0.749", ">=0.75"))}
                for r in holdout
            ], "body_band"),
            "outcome_by_volatility": breakdown([
                {**r, "volatility_band": _band(r["signal_candle_range_atr"], (0.5, 1.0, 1.5), ("<0.5", "0.5-0.999", "1.0-1.499", ">=1.5"))}
                for r in holdout
            ], "volatility_band"),
        },
        "signals": [r for r in records if r["signal_index"] + 1 < split or r["signal_index"] >= split],
    }


def run_directory(input_dir: Path) -> dict[str, Any]:
    assets, rejected = [], []
    for path in sorted(input_dir.glob("*.json")):
        try:
            assets.append(evaluate_asset(json.loads(path.read_text(encoding="utf-8"))))
        except (ValueError, json.JSONDecodeError) as exc:
            rejected.append({"file": path.name, "reason": str(exc)})
    if not assets:
        raise ValueError("No eligible asset histories were processed.")
    all_trades = [t for a in assets for t in a["signals"]]
    holdout = [t for a in assets for t in a["signals"] if t["signal_index"] >= a["split_index"]]
    development = [t for a in assets for t in a["signals"] if t["signal_index"] < a["split_index"]]
    return {
        "application": "SPECTRA-AI",
        "diagnostic": "production_four_indicator_baseline_autopsy",
        "source_files": len(list(input_dir.glob("*.json"))),
        "assets_processed": len(assets), "assets_rejected": len(rejected),
        "total_candles": sum(a["candles"] for a in assets),
        "strategy_unchanged": "EMA20/EMA50 + RSI14 + confirmed five-candle Williams Fractals; score 100",
        "timeframe": "1m", "outcome_horizon": "next 1m candle open to close (directional proxy)",
        "development": summarize(development), "unseen_holdout": summarize(holdout),
        "holdout_breakdowns": {
            "market": breakdown(holdout, "market"),
            "direction": breakdown(holdout, "direction"),
            "rsi14": breakdown([
                {**t, "band": _band(t["rsi14"], (40, 50, 60), ("<40", "40-49.99", "50-59.99", ">=60"))}
                for t in holdout
            ], "band"),
            "adx14": breakdown([
                {**t, "band": _band(t["adx14"], (15, 20, 25, 35), ("<15", "15-19.99", "20-24.99", "25-34.99", ">=35"))}
                for t in holdout
            ], "band"),
        },
        "asset_results": assets, "rejected_assets": rejected,
        "methodology": {
            "split": "70% chronological development / 30% unseen holdout per asset",
            "warmup": WARMUP, "entry": "next candle open",
            "expiry": "next candle close; close-to-close directional proxy only",
            "pushes": "reported separately; excluded from win-rate denominator",
            "no_parameter_tuning": True, "no_holdout_tuning": True,
            "no_payout_or_execution_model": True,
            "correlation_warning": "Signals overlap in time and across assets; Wilson intervals are descriptive and overstate precision under dependence. Subgroup differences are exploratory, not causal.",
            "scope": "Read-only research; no strategy/production changes; no orders.",
        },
        "research_only": True, "trading_enabled": False, "orders_placed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output", default="artifacts/baseline-autopsy/report.json")
    args = parser.parse_args()
    report = run_directory(Path(args.input_dir))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Assets processed/rejected: {report['assets_processed']}/{report['assets_rejected']}")
    print(f"Candles: {report['total_candles']}")
    for label in ("development", "unseen_holdout"):
        print(f"{label}: {report[label]}")
    print("Research only: true | Trading enabled: false | Orders placed: false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Explain historical SPECTRA signals without changing the trading strategy.

All diagnostic features are calculated from candles available at the signal
decision. The regime labels and warning thresholds are descriptive research
heuristics, not proven filters or predictions.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd


def build_trade_snapshot(
    candles: list[dict[str, Any]],
    indicators: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    """Build a point-in-time diagnostic snapshot; never reads future candles."""
    frame = pd.DataFrame(candles)
    required = {"open", "high", "low", "close"}
    if len(frame) < 60 or not required.issubset(frame.columns):
        return {"available": False, "reason": "INSUFFICIENT_OR_INVALID_HISTORY"}

    for column in required:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if not np.isfinite(frame[list(required)].to_numpy(dtype=float)).all():
        return {"available": False, "reason": "NON_FINITE_CANDLE_DATA"}

    close = frame["close"]
    high = frame["high"]
    low = frame["low"]
    ema20_series = close.ewm(span=20, adjust=False).mean()
    ema50_series = close.ewm(span=50, adjust=False).mean()
    true_range = pd.concat(
        [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
        axis=1,
    ).max(axis=1)
    atr_series = true_range.rolling(14, min_periods=14).mean()

    atr = float(atr_series.iloc[-1])
    price = float(close.iloc[-1])
    ema20 = float(indicators["ema20"])
    ema50 = float(indicators["ema50"])
    rsi = float(indicators["rsi"])
    if not np.isfinite([atr, price, ema20, ema50, rsi]).all() or atr <= 0:
        return {"available": False, "reason": "INDICATOR_SNAPSHOT_UNAVAILABLE"}

    ema20_slope = (
        (float(ema20_series.iloc[-1]) - float(ema20_series.iloc[-6])) / atr
        if len(frame) >= 6 else 0.0
    )
    ema_gap = (ema20 - ema50) / atr
    price_extension = (price - ema20) / atr

    last = frame.iloc[-1]
    candle_range = float(last["high"] - last["low"])
    body_ratio = (
        abs(float(last["close"] - last["open"])) / candle_range
        if candle_range > 0 else 0.0
    )
    recent_range = float(
        frame["high"].tail(10).max() - frame["low"].tail(10).min()
    ) / atr

    # These thresholds are intentionally labelled heuristic. They are not
    # strategy gates and do not affect whether a signal is generated.
    if abs(ema_gap) < 0.20 or abs(ema20_slope) < 0.05:
        regime = "RANGING_OR_WEAK_TREND"
    elif ema_gap > 0 and ema20_slope > 0:
        regime = "TRENDING_UP"
    elif ema_gap < 0 and ema20_slope < 0:
        regime = "TRENDING_DOWN"
    else:
        regime = "TRANSITIONAL_OR_CONFLICTING"

    checks = decision.get("checks", {})
    fractal = checks.get("williams_fractals", {})
    return {
        "available": True,
        "calculation": "POINT_IN_TIME_CANDLES_ONLY",
        "regime": regime,
        "regime_method": "HEURISTIC_EMA_GAP_AND_5_CANDLE_EMA20_SLOPE",
        "price": round(price, 8),
        "ema20": round(ema20, 8),
        "ema50": round(ema50, 8),
        "rsi14": round(rsi, 4),
        "adx14": round(float(indicators["adx14"]), 6) if indicators.get("adx14") is not None else None,
        "macd": round(float(indicators["macd"]), 10) if indicators.get("macd") is not None else None,
        "macd_signal": round(float(indicators["macd_signal"]), 10) if indicators.get("macd_signal") is not None else None,
        "macd_histogram": round(float(indicators["macd_histogram"]), 10) if indicators.get("macd_histogram") is not None else None,
        "bollinger_lower": round(float(indicators["bollinger_lower"]), 10) if indicators.get("bollinger_lower") is not None else None,
        "bollinger_middle": round(float(indicators["bollinger_middle"]), 10) if indicators.get("bollinger_middle") is not None else None,
        "bollinger_upper": round(float(indicators["bollinger_upper"]), 10) if indicators.get("bollinger_upper") is not None else None,
        "atr14": round(atr, 8),
        "ema20_ema50_gap_atr": round(ema_gap, 4),
        "ema20_slope_5_candles_atr": round(ema20_slope, 4),
        "price_distance_from_ema20_atr": round(price_extension, 4),
        "last_candle_body_to_range": round(body_ratio, 4),
        "recent_10_candle_range_atr": round(recent_range, 4),
        "fractal_structure": fractal.get("structure", "UNKNOWN"),
        "strategy_checks": checks,
    }


def _win_rate(rows: list[dict[str, Any]]) -> float | None:
    decisive = [r for r in rows if r.get("result") in ("WIN", "LOSS")]
    if not decisive:
        return None
    return round(
        sum(r["result"] == "WIN" for r in decisive) / len(decisive) * 100,
        2,
    )


def _group_summary(records: list[dict[str, Any]], key_fn, minimum_sample: int) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        groups[str(key_fn(record))].append(record)
    output = []
    for label, rows in sorted(groups.items()):
        decisive = [r for r in rows if r.get("result") in ("WIN", "LOSS")]
        if len(decisive) < minimum_sample:
            continue
        wins = sum(r["result"] == "WIN" for r in decisive)
        output.append({
            "group": label,
            "total_outcomes": len(rows),
            "decisive": len(decisive),
            "wins": wins,
            "losses": len(decisive) - wins,
            "pushes": sum(r.get("result") == "PUSH" for r in rows),
            "win_rate_percent": round(wins / len(decisive) * 100, 2),
        })
    return output


def _loss_explanations(record: dict[str, Any]) -> list[str]:
    snapshot = record.get("diagnostics") or {}
    if not snapshot.get("available"):
        return ["Diagnostic snapshot unavailable; no specific cause can be assigned."]
    notes = []
    regime = snapshot.get("regime")
    signal = record.get("signal")
    if regime in ("RANGING_OR_WEAK_TREND", "TRANSITIONAL_OR_CONFLICTING"):
        notes.append("The EMA-based regime heuristic did not show a clear aligned trend.")
    if abs(float(snapshot.get("ema20_ema50_gap_atr", 0))) < 0.20:
        notes.append("EMA20 and EMA50 were close relative to ATR, indicating weak separation.")
    slope = float(snapshot.get("ema20_slope_5_candles_atr", 0))
    if (signal == "BUY" and slope <= 0) or (signal == "SELL" and slope >= 0):
        notes.append("The recent EMA20 slope did not support the signal direction.")
    extension = float(snapshot.get("price_distance_from_ema20_atr", 0))
    if abs(extension) >= 1.5:
        notes.append("Price was extended at least 1.5 ATR from EMA20; late-entry risk is worth testing.")
    rsi = float(snapshot.get("rsi14", 50))
    if (signal == "BUY" and rsi <= 54) or (signal == "SELL" and rsi >= 46):
        notes.append("RSI was near the inner edge of the existing confirmation band.")
    if float(snapshot.get("last_candle_body_to_range", 1)) < 0.20:
        notes.append("The signal candle had a small body relative to its full range.")
    if not notes:
        notes.append("No obvious warning was detected by the current diagnostic heuristics.")
    return notes


class TradeAutopsy:
    """Aggregate per-trade explanations and compare observed outcomes."""

    def __init__(self, minimum_group_sample: int = 30):
        self.minimum_group_sample = max(5, int(minimum_group_sample))

    def generate(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        records = list(records)
        decisive = [r for r in records if r.get("result") in ("WIN", "LOSS")]
        wins = sum(r.get("result") == "WIN" for r in decisive)
        losses = sum(r.get("result") == "LOSS" for r in decisive)
        pushes = sum(r.get("result") == "PUSH" for r in records)

        enriched = []
        for record in records:
            item = dict(record)
            if item.get("result") == "LOSS":
                item["autopsy"] = _loss_explanations(item)
            elif item.get("result") == "WIN":
                item["autopsy"] = ["Winning outcome; retain its conditions for comparison."]
            else:
                item["autopsy"] = ["Non-decisive or unavailable outcome; excluded from win-rate comparisons."]
            enriched.append(item)

        def diagnostic(record, key, fallback="UNAVAILABLE"):
            return (record.get("diagnostics") or {}).get(key, fallback)

        breakdowns = {
            "symbol": _group_summary(decisive, lambda r: r.get("symbol", "UNKNOWN"), self.minimum_group_sample),
            "direction": _group_summary(decisive, lambda r: r.get("signal", "UNKNOWN"), self.minimum_group_sample),
            "market_regime": _group_summary(decisive, lambda r: diagnostic(r, "regime"), self.minimum_group_sample),
            "fractal_structure": _group_summary(decisive, lambda r: diagnostic(r, "fractal_structure"), self.minimum_group_sample),
            "rsi_band": _group_summary(
                decisive,
                lambda r: (
                    "35-40" if float(diagnostic(r, "rsi14", 50)) < 40
                    else "40-48" if float(diagnostic(r, "rsi14", 50)) <= 48
                    else "52-55" if float(diagnostic(r, "rsi14", 50)) <= 55
                    else "55-60" if float(diagnostic(r, "rsi14", 50)) <= 60
                    else "60-65"
                ),
                self.minimum_group_sample,
            ),
            "ema_separation_atr": _group_summary(
                decisive,
                lambda r: (
                    "below_0.20" if abs(float(diagnostic(r, "ema20_ema50_gap_atr", 0))) < 0.20
                    else "0.20_to_0.50" if abs(float(diagnostic(r, "ema20_ema50_gap_atr", 0))) < 0.50
                    else "0.50_or_more"
                ),
                self.minimum_group_sample,
            ),
            "entry_extension_atr": _group_summary(
                decisive,
                lambda r: (
                    "within_0.75" if abs(float(diagnostic(r, "price_distance_from_ema20_atr", 0))) <= 0.75
                    else "0.75_to_1.50" if abs(float(diagnostic(r, "price_distance_from_ema20_atr", 0))) <= 1.50
                    else "over_1.50"
                ),
                self.minimum_group_sample,
            ),
        }

        candidate_experiments = [
            "Compare results by market regime using a chronological out-of-sample split; do not exclude regimes until the result repeats.",
            "Test entry-extension buckets to determine whether signals far from EMA20 are systematically weaker.",
            "Compare BUY and SELL separately for each asset before considering asset-specific eligibility.",
            "Test EMA separation and slope as descriptive variables before turning either into a hard filter.",
            "Review RSI sub-ranges without changing the existing 52-65 BUY and 35-48 SELL bands.",
        ]

        return {
            "application": "SPECTRA-AI",
            "report_type": "TRADE_AUTOPSY",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "research_only": True,
            "trading_enabled": False,
            "strategy_changed": False,
            "summary": {
                "total_outcomes": len(records),
                "decisive_trades": len(decisive),
                "wins": wins,
                "losses": losses,
                "pushes": pushes,
                "win_rate_percent": round(wins / len(decisive) * 100, 2) if decisive else None,
                "minimum_group_sample": self.minimum_group_sample,
            },
            "breakdowns": breakdowns,
            "candidate_experiments": candidate_experiments,
            "individual_reviews": enriched,
            "interpretation_warning": (
                "Autopsy flags are hypotheses, not proven causes. Group differences are descriptive, "
                "may be affected by temporal dependence and selection bias, and require chronological "
                "out-of-sample validation before any strategy change."
            ),
        }

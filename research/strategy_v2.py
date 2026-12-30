"""Independent SPECTRA Strategy Research v2 families.

These strategies are research candidates, not validated trading systems.
They share the same input contract and return the result shape expected by
Backtester. No order execution or account interaction exists in this module.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


class _ResearchStrategy:
    MIN_SCORE = 80
    NAME = "base"

    @staticmethod
    def _result(signal="WAIT", score=0, reasons=None, checks=None):
        qualified = signal in ("BUY", "SELL") and score >= 80
        return {
            "signal": signal if qualified else "WAIT",
            "score": round(float(score), 2),
            "qualified": qualified,
            "reasons": list(reasons or []),
            "checks": dict(checks or {}),
            "strategy_name": "base",
            "research_only": True,
        }

    @staticmethod
    def _frame(candles):
        if isinstance(candles, pd.DataFrame):
            frame = candles.copy()
        elif isinstance(candles, list):
            frame = pd.DataFrame(candles)
        else:
            raise ValueError("Candles must be a DataFrame or list.")
        required = ["open", "high", "low", "close"]
        if len(frame) < 60 or any(c not in frame for c in required):
            raise ValueError("At least 60 valid OHLC candles are required.")
        for column in required:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        values = frame[required].to_numpy(dtype=float)
        if not np.isfinite(values).all():
            raise ValueError("Candle data contains non-finite prices.")
        if ((frame.high < frame.low) |
            (frame.high < frame[["open", "close"]].max(axis=1)) |
            (frame.low > frame[["open", "close"]].min(axis=1))).any():
            raise ValueError("Candle OHLC relationships are invalid.")
        return frame.reset_index(drop=True)

    @staticmethod
    def _features(df):
        close = df.close
        previous = close.shift(1)
        tr = pd.concat([
            df.high - df.low,
            (df.high - previous).abs(),
            (df.low - previous).abs(),
        ], axis=1).max(axis=1)
        atr = tr.rolling(14).mean()
        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()
        return atr, ema20, ema50

    @classmethod
    def _finish(cls, direction, score, reasons, checks):
        result = cls._result(direction, score, reasons, checks)
        result["strategy_name"] = cls.NAME
        result["research_only"] = True
        return result


class TrendPullbackStrategy(_ResearchStrategy):
    """Trend alignment followed by a pullback and directional close."""

    NAME = "trend_pullback"

    @classmethod
    def analyze(cls, candles, indicators=None):
        df = cls._frame(candles)
        atr, ema20, ema50 = cls._features(df)
        last, prior = df.iloc[-1], df.iloc[-2]
        volatility = float(atr.iloc[-1])
        if not np.isfinite(volatility) or volatility <= 0:
            return cls._finish("WAIT", 0, ["ATR_UNAVAILABLE"], {})
        up = ema20.iloc[-1] > ema50.iloc[-1] and ema20.iloc[-1] > ema20.iloc[-4]
        down = ema20.iloc[-1] < ema50.iloc[-1] and ema20.iloc[-1] < ema20.iloc[-4]
        direction = "BUY" if up else "SELL" if down else "WAIT"
        if direction == "WAIT":
            return cls._finish("WAIT", 0, ["NO_ALIGNED_TREND"], {"ema20": float(ema20.iloc[-1]), "ema50": float(ema50.iloc[-1])})
        touched = (
            last.low <= ema20.iloc[-1] and last.close > ema20.iloc[-1]
            if direction == "BUY" else
            last.high >= ema20.iloc[-1] and last.close < ema20.iloc[-1]
        )
        candle_confirm = (
            last.close > last.open and last.close > prior.close
            if direction == "BUY" else
            last.close < last.open and last.close < prior.close
        )
        separation = abs(ema20.iloc[-1] - ema50.iloc[-1]) / volatility
        score = 30 + (30 if touched else 0) + (25 if candle_confirm else 0) + (15 if separation >= 0.15 else 0)
        reasons = [] if score >= 80 else [
            name for ok, name in [
                (touched, "PULLBACK_NOT_CONFIRMED"),
                (candle_confirm, "DIRECTIONAL_CLOSE_NOT_CONFIRMED"),
                (separation >= 0.15, "TREND_SEPARATION_TOO_SMALL"),
            ] if not ok
        ]
        return cls._finish(direction, score, reasons, {"pullback": bool(touched), "candle_confirmation": bool(candle_confirm), "ema_separation_atr": round(float(separation), 4)})


class BreakoutRetestStrategy(_ResearchStrategy):
    """Prior-range breakout followed by a retest and close beyond the level."""

    NAME = "breakout_retest"

    @classmethod
    def analyze(cls, candles, indicators=None):
        df = cls._frame(candles)
        # The breakout candle is df.iloc[-2]. Build the reference range
        # only from the 20 candles BEFORE that breakout candle. Including
        # the breakout candle makes close > range_high (or close < range_low)
        # mathematically impossible for valid OHLC data.
        prior = df.iloc[-22:-2]
        last = df.iloc[-1]
        atr, _, _ = cls._features(df)
        current_atr = float(atr.iloc[-1])
        if not np.isfinite(current_atr) or current_atr <= 0:
            return cls._finish("WAIT", 0, ["ATR_UNAVAILABLE"], {})
        resistance = float(prior.high.max())
        support = float(prior.low.min())
        # Require the previous candle to have crossed the range boundary;
        # current candle must retest that boundary and close back outside.
        previous = df.iloc[-2]
        bull_break = previous.close > resistance
        bear_break = previous.close < support
        bull_retest = bull_break and last.low <= resistance + 0.15 * current_atr and last.close > resistance
        bear_retest = bear_break and last.high >= support - 0.15 * current_atr and last.close < support
        direction = "BUY" if bull_retest else "SELL" if bear_retest else "WAIT"
        if direction == "WAIT":
            return cls._finish("WAIT", 0, ["BREAKOUT_RETEST_NOT_CONFIRMED"], {"range_high": resistance, "range_low": support})
        body = abs(float(last.close - last.open)) / current_atr
        score = 55 + (25 if body >= 0.25 else 0) + (20 if (last.close > last.open if direction == "BUY" else last.close < last.open) else 0)
        return cls._finish(direction, score, [] if score >= 80 else ["BREAKOUT_CANDLE_TOO_WEAK"], {"range_level": resistance if direction == "BUY" else support, "body_atr": round(body, 4), "retest_confirmed": True})


class VolatilityMomentumStrategy(_ResearchStrategy):
    """ATR expansion with directional range and close-location confirmation."""

    NAME = "volatility_momentum"

    @classmethod
    def analyze(cls, candles, indicators=None):
        df = cls._frame(candles)
        atr, ema20, ema50 = cls._features(df)
        last = df.iloc[-1]
        current_atr = float(atr.iloc[-1])
        baseline = float(atr.iloc[-31:-1].median())
        if not np.isfinite([current_atr, baseline]).all() or baseline <= 0:
            return cls._finish("WAIT", 0, ["ATR_BASELINE_UNAVAILABLE"], {})
        expansion = current_atr / baseline
        candle_range = float(last.high - last.low)
        if candle_range <= 0:
            return cls._finish("WAIT", 0, ["INVALID_CURRENT_RANGE"], {})
        close_position = float((last.close - last.low) / candle_range)
        direction = "BUY" if last.close > last.open and ema20.iloc[-1] > ema50.iloc[-1] else "SELL" if last.close < last.open and ema20.iloc[-1] < ema50.iloc[-1] else "WAIT"
        if direction == "WAIT":
            return cls._finish("WAIT", 0, ["DIRECTIONAL_ALIGNMENT_MISSING"], {"atr_expansion": round(expansion, 4)})
        expansion_ok = expansion >= 1.15
        close_ok = close_position >= 0.75 if direction == "BUY" else close_position <= 0.25
        score = 35 + (35 if expansion_ok else 0) + (30 if close_ok else 0)
        reasons = [] if score >= 80 else [
            name for ok, name in [(expansion_ok, "VOLATILITY_EXPANSION_NOT_CONFIRMED"), (close_ok, "CLOSE_LOCATION_NOT_CONFIRMED")] if not ok
        ]
        return cls._finish(direction, score, reasons, {"atr_expansion": round(expansion, 4), "close_position": round(close_position, 4)})


STRATEGY_FAMILIES = {
    TrendPullbackStrategy.NAME: TrendPullbackStrategy,
    BreakoutRetestStrategy.NAME: BreakoutRetestStrategy,
    VolatilityMomentumStrategy.NAME: VolatilityMomentumStrategy,
}


def build_strategy(name: str):
    """Return a fresh strategy class instance interface for a known family."""
    try:
        return STRATEGY_FAMILIES[name]()
    except KeyError as exc:
        raise ValueError(f"Unknown Strategy Research v2 family: {name}") from exc

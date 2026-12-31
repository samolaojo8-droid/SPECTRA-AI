"""Research-only seven-component SPECTRA strategy candidate.

The production four-component StrategyEngine is deliberately untouched.
This candidate must be evaluated out of sample before any production use.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from engine.strategy import StrategyEngine


class SevenComponentStrategyEngine:
    MIN_SCORE = 100
    COMPONENT_COUNT = 7
    ADX_MINIMUM = 20.0

    @classmethod
    def analyze(cls, candles, indicators):
        df, error = StrategyEngine._normalize_candles(candles)
        if error:
            return cls._result("NO TRADE", 0, [error], {})

        if not isinstance(indicators, dict):
            return cls._result("NO TRADE", 0, ["INVALID_INDICATOR_DATA"], {})

        try:
            price = float(indicators["price"])
            ema20 = float(indicators["ema20"])
            ema50 = float(indicators["ema50"])
            rsi = float(indicators["rsi"])
            adx = float(indicators["adx14"])
            macd = float(indicators["macd"])
            macd_signal = float(indicators["macd_signal"])
            bb_middle = float(indicators["bollinger_middle"])
            bb_upper = float(indicators["bollinger_upper"])
            bb_lower = float(indicators["bollinger_lower"])
        except (KeyError, TypeError, ValueError):
            return cls._result("NO TRADE", 0, ["MISSING_SEVEN_COMPONENT_DATA"], {})

        values = [price, ema20, ema50, rsi, adx, macd, macd_signal,
                  bb_middle, bb_upper, bb_lower]
        if not np.isfinite(values).all():
            return cls._result("NO TRADE", 0, ["NON_FINITE_INDICATOR_DATA"], {})
        if price <= 0 or not 0 <= rsi <= 100 or adx < 0 or bb_lower > bb_middle or bb_middle > bb_upper:
            return cls._result("NO TRADE", 0, ["INVALID_INDICATOR_VALUES"], {})
        if not np.isclose(price, float(df["close"].iloc[-1])):
            return cls._result("NO TRADE", 0, ["PRICE_AND_CANDLE_MISMATCH"], {})

        if price > ema20 > ema50:
            direction = "BUY"
        elif price < ema20 < ema50:
            direction = "SELL"
        else:
            direction = None

        structure = StrategyEngine._market_structure(df)
        rsi_pass = (
            52 <= rsi <= 65 if direction == "BUY"
            else 35 <= rsi <= 48 if direction == "SELL"
            else False
        )
        fractal_pass = (
            structure == "BULLISH" if direction == "BUY"
            else structure == "BEARISH" if direction == "SELL"
            else False
        )
        adx_pass = adx >= cls.ADX_MINIMUM
        macd_pass = (
            macd > macd_signal if direction == "BUY"
            else macd < macd_signal if direction == "SELL"
            else False
        )
        # Require price on the directional half of the bands but not already
        # outside the outer band; this avoids treating an extreme excursion as
        # a confirmation. This is a predeclared research hypothesis.
        bollinger_pass = (
            bb_middle <= price <= bb_upper if direction == "BUY"
            else bb_lower <= price <= bb_middle if direction == "SELL"
            else False
        )

        checks = {
            "ema20": {"value": round(ema20, 8), "passed": direction is not None},
            "ema50": {"value": round(ema50, 8), "passed": direction is not None},
            "rsi14": {"value": round(rsi, 2), "passed": rsi_pass},
            "williams_fractals": {"structure": structure, "passed": fractal_pass},
            "adx14": {"value": round(adx, 4), "minimum": cls.ADX_MINIMUM, "passed": adx_pass},
            "macd": {"value": round(macd, 8), "signal": round(macd_signal, 8), "passed": macd_pass},
            "bollinger_bands": {
                "lower": round(bb_lower, 8), "middle": round(bb_middle, 8),
                "upper": round(bb_upper, 8), "passed": bollinger_pass,
            },
        }
        passed = sum(bool(item["passed"]) for item in checks.values())
        score = round(passed / cls.COMPONENT_COUNT * 100, 2)
        reasons = [name.upper() + "_NOT_CONFIRMED" for name, item in checks.items() if not item["passed"]]

        if passed == cls.COMPONENT_COUNT and direction in {"BUY", "SELL"}:
            return cls._result(
                direction, 100,
                ["ALL_SEVEN_RESEARCH_COMPONENTS_AGREE"],
                checks,
            )
        return cls._result("WAIT", score, reasons or ["SEVEN_COMPONENT_CONFLUENCE_INCOMPLETE"], checks)

    @staticmethod
    def _result(signal, score, reasons, checks):
        qualified = signal in {"BUY", "SELL"}
        return {
            "signal": signal,
            "score": float(score),
            "reasons": reasons,
            "checks": checks,
            "qualified": qualified,
            "research_only": True,
            "production_enabled": False,
            "trading_enabled": False,
        }

import numpy as np
import pandas as pd


class StrategyEngine:
    """
    Strict four-component confluence strategy.

    A directional candidate requires all four checks to agree:
    1. Price is on the correct side of EMA 20.
    2. EMA 20 is on the correct side of EMA 50.
    3. RSI 14 is inside the existing momentum-confirmation band.
    4. Confirmed five-candle fractals show matching market structure.

    Any disagreement produces WAIT. This class does not execute orders.
    """

    MIN_SCORE = 100

    @staticmethod
    def _result(signal, score, reasons, checks):
        qualified = signal in ("BUY", "SELL")
        return {
            "signal": signal,
            "score": round(float(score), 2),
            "reasons": reasons,
            "checks": checks,
            "qualified": qualified,
        }

    @staticmethod
    def _market_structure(df):
        highs = df["high"].to_numpy(dtype=float)
        lows = df["low"].to_numpy(dtype=float)

        swing_highs = []
        swing_lows = []

        # A standard five-candle Williams fractal needs two candles
        # on each side. The final two candles cannot confirm a fractal.
        for i in range(2, len(df) - 2):
            if (
                highs[i] > highs[i - 1]
                and highs[i] > highs[i - 2]
                and highs[i] > highs[i + 1]
                and highs[i] > highs[i + 2]
            ):
                swing_highs.append((i, highs[i]))

            if (
                lows[i] < lows[i - 1]
                and lows[i] < lows[i - 2]
                and lows[i] < lows[i + 1]
                and lows[i] < lows[i + 2]
            ):
                swing_lows.append((i, lows[i]))

        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return "UNKNOWN"

        previous_high, latest_high = (
            swing_highs[-2][1], swing_highs[-1][1]
        )
        previous_low, latest_low = (
            swing_lows[-2][1], swing_lows[-1][1]
        )

        if latest_high > previous_high and latest_low > previous_low:
            return "BULLISH"

        if latest_high < previous_high and latest_low < previous_low:
            return "BEARISH"

        return "RANGING"

    @staticmethod
    def _normalize_candles(candles):
        if isinstance(candles, pd.DataFrame):
            df = candles.copy()
        elif isinstance(candles, list):
            df = pd.DataFrame(candles)
        else:
            return None, "INVALID_CANDLE_INPUT"

        if len(df) < 60:
            return None, "INSUFFICIENT_CANDLE_HISTORY"

        required = ["open", "high", "low", "close"]
        if not all(column in df.columns for column in required):
            return None, "INVALID_CANDLE_STRUCTURE"

        for column in required:
            df[column] = pd.to_numeric(df[column], errors="coerce")

        values = df[required].to_numpy(dtype=float)
        if not np.isfinite(values).all():
            return None, "INVALID_PRICE_DATA"

        if (
            (df["high"] < df["low"]).any()
            or (df["high"] < df[["open", "close"]].max(axis=1)).any()
            or (df["low"] > df[["open", "close"]].min(axis=1)).any()
        ):
            return None, "INCONSISTENT_CANDLE_DATA"

        return df.reset_index(drop=True), None

    @classmethod
    def analyze(cls, candles, indicators):
        df, error = cls._normalize_candles(candles)
        if error:
            return cls._result("NO TRADE", 0, [error], {})

        if not isinstance(indicators, dict):
            return cls._result(
                "NO TRADE", 0, ["INVALID_INDICATOR_DATA"], {}
            )

        try:
            ema20 = float(indicators["ema20"])
            ema50 = float(indicators["ema50"])
            rsi = float(indicators["rsi"])
            price = float(indicators["price"])
        except (KeyError, TypeError, ValueError):
            return cls._result(
                "NO TRADE", 0, ["MISSING_INDICATORS"], {}
            )

        if not np.isfinite([ema20, ema50, rsi, price]).all():
            return cls._result(
                "NO TRADE", 0, ["NON_FINITE_INDICATORS"], {}
            )

        if not 0 <= rsi <= 100:
            return cls._result("NO TRADE", 0, ["INVALID_RSI"], {})

        if price <= 0:
            return cls._result("NO TRADE", 0, ["INVALID_PRICE"], {})

        if not np.isclose(price, float(df["close"].iloc[-1])):
            return cls._result(
                "NO TRADE", 0, ["PRICE_AND_CANDLE_MISMATCH"], {}
            )

        # Determine direction from the complete EMA stack. A crossover
        # without price confirmation is not a directional setup.
        if price > ema20 > ema50:
            direction = "BUY"
        elif price < ema20 < ema50:
            direction = "SELL"
        else:
            direction = None

        structure = cls._market_structure(df)

        if direction == "BUY":
            rsi_confirmed = 52 <= rsi <= 65
            structure_confirmed = structure == "BULLISH"
        elif direction == "SELL":
            rsi_confirmed = 35 <= rsi <= 48
            structure_confirmed = structure == "BEARISH"
        else:
            rsi_confirmed = False
            structure_confirmed = False

        checks = {
            "ema20": {
                "value": round(ema20, 8),
                "condition": (
                    "PRICE_ABOVE_EMA20" if direction == "BUY"
                    else "PRICE_BELOW_EMA20" if direction == "SELL"
                    else "EMA_STACK_NOT_ALIGNED"
                ),
                "passed": direction is not None,
            },
            "ema50": {
                "value": round(ema50, 8),
                "condition": (
                    "EMA20_ABOVE_EMA50" if direction == "BUY"
                    else "EMA20_BELOW_EMA50" if direction == "SELL"
                    else "EMA_STACK_NOT_ALIGNED"
                ),
                "passed": direction is not None,
            },
            "rsi14": {
                "value": round(rsi, 2),
                "condition": (
                    "BULLISH_MOMENTUM_52_TO_65" if direction == "BUY"
                    else "BEARISH_MOMENTUM_35_TO_48" if direction == "SELL"
                    else "NO_DIRECTIONAL_RSI_BAND"
                ),
                "passed": rsi_confirmed,
            },
            "williams_fractals": {
                "structure": structure,
                "confirmation": "CONFIRMED_FIVE_CANDLE_FRACTALS",
                "passed": structure_confirmed,
            },
        }

        passed = sum(
            1 for item in checks.values() if item["passed"]
        )
        score = passed * 25

        reasons = []
        if direction is None:
            reasons.append("EMA20_EMA50_PRICE_ALIGNMENT_FAILED")
        if direction is not None and not rsi_confirmed:
            reasons.append("RSI14_MOMENTUM_NOT_CONFIRMED")
        if direction is not None and not structure_confirmed:
            reasons.append("WILLIAMS_FRACTAL_STRUCTURE_NOT_CONFIRMED")

        if passed == 4 and direction in ("BUY", "SELL"):
            return cls._result(
                direction,
                100,
                ["ALL_FOUR_CONFLUENCE_COMPONENTS_AGREE"],
                checks,
            )

        return cls._result(
            "WAIT",
            score,
            reasons or ["FOUR_COMPONENT_CONFLUENCE_INCOMPLETE"],
            checks,
        )

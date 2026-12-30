import numpy as np
import pandas as pd


class StrategyEngine:

    MIN_SCORE = 80

    WEIGHTS = {
        "trend": 25,
        "structure": 25,
        "momentum": 20,
        "price_action": 20,
        "market_quality": 10,
    }

    @staticmethod
    def _result(signal, score, reasons, checks):
        return {
            "signal": signal,
            "score": round(score, 2),
            "reasons": reasons,
            "checks": checks,
            "qualified": signal in ("BUY", "SELL"),
        }

    @staticmethod
    def _market_structure(df):
        highs = df["high"].to_numpy()
        lows = df["low"].to_numpy()

        swing_highs = []
        swing_lows = []

        # Only completed fractals are considered.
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
            swing_highs[-2][1],
            swing_highs[-1][1],
        )

        previous_low, latest_low = (
            swing_lows[-2][1],
            swing_lows[-1][1],
        )

        higher_high = latest_high > previous_high
        higher_low = latest_low > previous_low

        lower_high = latest_high < previous_high
        lower_low = latest_low < previous_low

        if higher_high and higher_low:
            return "BULLISH"

        if lower_high and lower_low:
            return "BEARISH"

        return "RANGING"

    @staticmethod
    def _momentum(rsi, direction):

        if direction == "BUY":

            if 52 <= rsi <= 65:
                return 20

            if 50 <= rsi < 52 or 65 < rsi <= 70:
                return 12

            return 0

        if direction == "SELL":

            if 35 <= rsi <= 48:
                return 20

            if 30 <= rsi < 35 or 48 < rsi <= 50:
                return 12

            return 0

        return 0

    @staticmethod
    def _price_action(df, direction):

        current = df.iloc[-1]
        previous = df.iloc[-2]

        open_price = float(current["open"])
        close_price = float(current["close"])
        high = float(current["high"])
        low = float(current["low"])

        candle_range = high - low

        if candle_range <= 0:
            return 0, "INVALID_CANDLE"

        body = abs(close_price - open_price)
        body_ratio = body / candle_range

        close_position = (close_price - low) / candle_range

        bullish_engulfing = (
            previous["close"] < previous["open"]
            and close_price > open_price
            and open_price <= previous["close"]
            and close_price >= previous["open"]
        )

        bearish_engulfing = (
            previous["close"] > previous["open"]
            and close_price < open_price
            and open_price >= previous["close"]
            and close_price <= previous["open"]
        )

        if direction == "BUY":

            if bullish_engulfing:
                return 20, "BULLISH_ENGULFING"

            if body_ratio >= 0.65 and close_position >= 0.75:
                return 20, "STRONG_BULLISH_CANDLE"

            if close_price > open_price and close_position >= 0.65:
                return 12, "MODERATE_BULLISH_CANDLE"

        if direction == "SELL":

            if bearish_engulfing:
                return 20, "BEARISH_ENGULFING"

            if body_ratio >= 0.65 and close_position <= 0.25:
                return 20, "STRONG_BEARISH_CANDLE"

            if close_price < open_price and close_position <= 0.35:
                return 12, "MODERATE_BEARISH_CANDLE"

        return 0, "NO_CONFIRMATION"

    @staticmethod
    def _market_quality(df):

        previous_close = df["close"].shift(1)

        true_range = pd.concat(
            [
                df["high"] - df["low"],
                (df["high"] - previous_close).abs(),
                (df["low"] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)

        atr = true_range.rolling(14).mean()

        current_atr = atr.iloc[-1]
        median_atr = atr.iloc[-30:].median()

        if (
            not np.isfinite(current_atr)
            or not np.isfinite(median_atr)
            or median_atr <= 0
        ):
            return 0, "INSUFFICIENT_VOLATILITY_DATA"

        ratio = current_atr / median_atr

        if ratio < 0.5:
            return 0, "VERY_LOW_VOLATILITY"

        if ratio > 2.5:
            return 0, "ABNORMAL_VOLATILITY"

        if ratio > 1.8:
            return 5, "ELEVATED_VOLATILITY"

        return 10, "NORMAL_VOLATILITY"

    @classmethod
    def analyze(cls, candles, indicators):

        # The analysis pipeline supplies a DataFrame, while research and
        # backtest callers may supply a list of candle dictionaries.
        # Normalize both supported inputs before checking history length.
        if isinstance(candles, pd.DataFrame):
            df = candles.copy()
        elif isinstance(candles, list):
            df = pd.DataFrame(candles)
        else:
            return cls._result(
                "NO TRADE", 0,
                ["INVALID_CANDLE_INPUT"], {}
            )

        if len(df) < 60:
            return cls._result(
                "NO TRADE", 0,
                ["INSUFFICIENT_CANDLE_HISTORY"], {}
            )

        required = ["open", "high", "low", "close"]

        if not all(column in df.columns for column in required):
            return cls._result(
                "NO TRADE", 0,
                ["INVALID_CANDLE_STRUCTURE"], {}
            )

        for column in required:
            df[column] = pd.to_numeric(
                df[column], errors="coerce"
            )

        if not np.isfinite(
            df[required].to_numpy()
        ).all():
            return cls._result(
                "NO TRADE", 0,
                ["INVALID_PRICE_DATA"], {}
            )

        if (
            (df["high"] < df["low"]).any()
            or (df["high"] < df[["open", "close"]].max(axis=1)).any()
            or (df["low"] > df[["open", "close"]].min(axis=1)).any()
        ):
            return cls._result(
                "NO TRADE", 0,
                ["INCONSISTENT_CANDLE_DATA"], {}
            )

        if not isinstance(indicators, dict):
            return cls._result(
                "NO TRADE", 0,
                ["INVALID_INDICATOR_DATA"], {}
            )

        try:
            ema20 = float(indicators["ema20"])
            ema50 = float(indicators["ema50"])
            rsi = float(indicators["rsi"])
            price = float(indicators["price"])

        except (KeyError, TypeError, ValueError):
            return cls._result(
                "NO TRADE", 0,
                ["MISSING_INDICATORS"], {}
            )

        if not np.isfinite([ema20, ema50, rsi, price]).all():
            return cls._result(
                "NO TRADE", 0,
                ["NON_FINITE_INDICATORS"], {}
            )

        if not 0 <= rsi <= 100:
            return cls._result(
                "NO TRADE", 0,
                ["INVALID_RSI"], {}
            )

        if price <= 0:
            return cls._result(
                "NO TRADE", 0,
                ["INVALID_PRICE"], {}
            )

        if not np.isclose(price, df["close"].iloc[-1]):
            return cls._result(
                "NO TRADE", 0,
                ["PRICE_AND_CANDLE_MISMATCH"], {}
            )

        # Determine market direction.

        if ema20 > ema50:
            direction = "BUY"

        elif ema20 < ema50:
            direction = "SELL"

        else:
            return cls._result(
                "WAIT", 0,
                ["NO_CLEAR_TREND"], {}
            )

        # 1. Trend score: 25 points.

        trend_score = 25

        # 2. Market structure: 25 points.

        structure = cls._market_structure(df)

        structure_score = (
            25 if (
                direction == "BUY" and structure == "BULLISH"
            ) or (
                direction == "SELL" and structure == "BEARISH"
            ) else 0
        )

        # 3. Momentum: 20 points.

        momentum_score = cls._momentum(rsi, direction)

        # 4. Price action: 20 points.

        price_action_score, candle_pattern = (
            cls._price_action(df, direction)
        )

        # 5. Market quality: 10 points.

        quality_score, quality_status = (
            cls._market_quality(df)
        )

        score = (
            trend_score
            + structure_score
            + momentum_score
            + price_action_score
            + quality_score
        )

        checks = {
            "trend": direction,
            "structure": structure,
            "rsi": round(rsi, 2),
            "momentum_score": momentum_score,
            "candle_pattern": candle_pattern,
            "price_action_score": price_action_score,
            "market_quality": quality_status,
            "market_quality_score": quality_score,
            "trend_score": trend_score,
            "structure_score": structure_score,
        }

        reasons = []

        if structure_score == 0:
            reasons.append("STRUCTURE_NOT_CONFIRMED")

        if momentum_score == 0:
            reasons.append("MOMENTUM_NOT_CONFIRMED")

        if price_action_score == 0:
            reasons.append("PRICE_ACTION_NOT_CONFIRMED")

        if quality_score == 0:
            reasons.append("MARKET_QUALITY_FAILED")

        # Hard qualification gates.

        qualified = (
            score >= cls.MIN_SCORE
            and structure_score == 25
            and momentum_score >= 12
            and price_action_score >= 12
            and quality_score >= 5
        )

        if qualified:
            return cls._result(
                direction,
                score,
                ["ALL_QUALIFICATION_CONDITIONS_MET"],
                checks,
            )

        return cls._result(
            "WAIT",
            score,
            reasons or ["INSUFFICIENT_SIGNAL_QUALITY"],
            checks,
        )
import pandas as pd
import numpy as np


class IndicatorEngine:

    @staticmethod
    def validate_candles(candles):
        if candles is None:
            raise ValueError("At least 60 candles are required.")

        df = pd.DataFrame(candles)

        if df.empty or len(df) < 60:
            raise ValueError("At least 60 candles are required.")

        required = ["open", "high", "low", "close"]

        if not all(col in df.columns for col in required):
            raise ValueError("Invalid candle structure.")

        for col in required:
            df[col] = pd.to_numeric(df[col], errors="coerce")

        if df[required].isna().any().any():
            raise ValueError("Invalid candle prices.")

        if not np.isfinite(df[required].to_numpy()).all():
            raise ValueError("Non-finite candle prices.")

        if (df["high"] < df["low"]).any():
            raise ValueError("Invalid high/low relationship.")

        if (df["high"] < df[["open", "close"]].max(axis=1)).any():
            raise ValueError("High is below open or close.")

        if (df["low"] > df[["open", "close"]].min(axis=1)).any():
            raise ValueError("Low is above open or close.")

        return df.reset_index(drop=True)

    @staticmethod
    def calculate_ema(series, period):
        return series.ewm(
            span=period,
            adjust=False
        ).mean()

    @staticmethod
    def calculate_rsi(series, period=14):
        delta = series.diff()

        gains = delta.clip(lower=0)
        losses = -delta.clip(upper=0)

        avg_gain = gains.ewm(
            alpha=1 / period,
            min_periods=period,
            adjust=False
        ).mean()

        avg_loss = losses.ewm(
            alpha=1 / period,
            min_periods=period,
            adjust=False
        ).mean()

        rs = avg_gain / avg_loss.replace(0, np.nan)

        rsi = 100 - (100 / (1 + rs))

        rsi = rsi.mask(
            (avg_loss == 0) & (avg_gain > 0),
            100
        )

        rsi = rsi.mask(
            (avg_gain == 0) & (avg_loss > 0),
            0
        )

        rsi = rsi.mask(
            (avg_gain == 0) & (avg_loss == 0),
            50
        )

        return rsi

    @staticmethod
    def calculate_fractals(df):
        highs = df["high"]
        lows = df["low"]

        # Detect potential upper fractals.
        # Two candles on the left and one on the right.
        upper = (
            (highs.shift(2) < highs) &
            (highs.shift(1) < highs) &
            (highs.shift(-1) < highs)
        )

        # Detect potential lower fractals.
        # Two candles on the left and one on the right.
        lower = (
            (lows.shift(2) > lows) &
            (lows.shift(1) > lows) &
            (lows.shift(-1) > lows)
        )

        return upper, lower

    @classmethod
    def analyze(cls, candles):
        df = cls.validate_candles(candles)

        df["ema20"] = cls.calculate_ema(
            df["close"],
            20
        )

        df["ema50"] = cls.calculate_ema(
            df["close"],
            50
        )

        df["rsi"] = cls.calculate_rsi(
            df["close"],
            14
        )

        upper, lower = cls.calculate_fractals(df)

        # A fractal is confirmed only after two
        # completed candles have formed on its right.
        latest_confirmed_upper = upper.iloc[:-2]
        latest_confirmed_lower = lower.iloc[:-2]

        upper_indices = np.flatnonzero(
            latest_confirmed_upper.to_numpy()
        )

        lower_indices = np.flatnonzero(
            latest_confirmed_lower.to_numpy()
        )

        upper_fractal = (
            float(df["high"].iloc[upper_indices[-1]])
            if len(upper_indices)
            else None
        )

        lower_fractal = (
            float(df["low"].iloc[lower_indices[-1]])
            if len(lower_indices)
            else None
        )

        current = df.iloc[-1]

        ema20 = float(current["ema20"])
        ema50 = float(current["ema50"])
        rsi = float(current["rsi"])

        if not all(
            np.isfinite(value)
            for value in [ema20, ema50, rsi]
        ):
            raise ValueError("Indicator calculation incomplete.")

        if ema20 > ema50:
            trend = "BULLISH"

        elif ema20 < ema50:
            trend = "BEARISH"

        else:
            trend = "NEUTRAL"

        return {
            "price": float(current["close"]),
            "ema20": ema20,
            "ema50": ema50,
            "rsi": rsi,
            "trend": trend,
            "upper_fractal": upper_fractal,
            "lower_fractal": lower_fractal,
            "candles_analyzed": len(df)
        }

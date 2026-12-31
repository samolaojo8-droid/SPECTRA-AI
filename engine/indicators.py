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
        return series.ewm(span=period, adjust=False).mean()

    @staticmethod
    def calculate_rsi(series, period=14):
        delta = series.diff()
        gains = delta.clip(lower=0)
        losses = -delta.clip(upper=0)

        avg_gain = gains.ewm(
            alpha=1 / period, min_periods=period, adjust=False
        ).mean()
        avg_loss = losses.ewm(
            alpha=1 / period, min_periods=period, adjust=False
        ).mean()

        rs = avg_gain / avg_loss.replace(0, np.nan)
        rsi = 100 - (100 / (1 + rs))
        rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100)
        rsi = rsi.mask((avg_gain == 0) & (avg_loss > 0), 0)
        rsi = rsi.mask((avg_gain == 0) & (avg_loss == 0), 50)
        return rsi

    @staticmethod
    def calculate_fractals(df):
        highs = df["high"]
        lows = df["low"]
        upper = (
            (highs.shift(2) < highs)
            & (highs.shift(1) < highs)
            & (highs.shift(-1) < highs)
        )
        lower = (
            (lows.shift(2) > lows)
            & (lows.shift(1) > lows)
            & (lows.shift(-1) > lows)
        )
        return upper, lower

    @staticmethod
    def calculate_adx(df, period=14):
        """Wilder-style ADX; returns the full ADX series."""
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float)

        up_move = high.diff()
        down_move = -low.diff()
        plus_dm = pd.Series(
            np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
            index=df.index,
        )
        minus_dm = pd.Series(
            np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
            index=df.index,
        )

        previous_close = close.shift(1)
        true_range = pd.concat(
            [
                high - low,
                (high - previous_close).abs(),
                (low - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)

        alpha = 1 / period
        atr = true_range.ewm(
            alpha=alpha, min_periods=period, adjust=False
        ).mean()
        plus_smoothed = plus_dm.ewm(
            alpha=alpha, min_periods=period, adjust=False
        ).mean()
        minus_smoothed = minus_dm.ewm(
            alpha=alpha, min_periods=period, adjust=False
        ).mean()

        plus_di = 100 * plus_smoothed / atr.replace(0, np.nan)
        minus_di = 100 * minus_smoothed / atr.replace(0, np.nan)
        denominator = (plus_di + minus_di).replace(0, np.nan)
        dx = 100 * (plus_di - minus_di).abs() / denominator
        adx = dx.ewm(alpha=alpha, min_periods=period, adjust=False).mean()
        return adx

    @classmethod
    def calculate_macd(cls, series, fast=12, slow=26, signal=9):
        """Return MACD line, signal line and histogram as aligned Series."""
        if fast <= 0 or slow <= fast or signal <= 0:
            raise ValueError("MACD periods must satisfy 0 < fast < slow and signal > 0.")
        macd_line = cls.calculate_ema(series, fast) - cls.calculate_ema(series, slow)
        signal_line = cls.calculate_ema(macd_line, signal)
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def calculate_bollinger_bands(series, period=20, deviations=2.0):
        """Return middle, upper and lower Bollinger Band Series."""
        if period <= 0 or deviations <= 0:
            raise ValueError("Bollinger period and deviations must be positive.")
        middle = series.rolling(window=period, min_periods=period).mean()
        standard_deviation = series.rolling(
            window=period, min_periods=period
        ).std(ddof=0)
        upper = middle + deviations * standard_deviation
        lower = middle - deviations * standard_deviation
        return lower, middle, upper

    @classmethod
    def analyze(cls, candles):
        df = cls.validate_candles(candles)

        df["ema20"] = cls.calculate_ema(df["close"], 20)
        df["ema50"] = cls.calculate_ema(df["close"], 50)
        df["rsi"] = cls.calculate_rsi(df["close"], 14)

        upper, lower = cls.calculate_fractals(df)
        latest_confirmed_upper = upper.iloc[:-2]
        latest_confirmed_lower = lower.iloc[:-2]
        upper_indices = np.flatnonzero(latest_confirmed_upper.to_numpy())
        lower_indices = np.flatnonzero(latest_confirmed_lower.to_numpy())

        upper_fractal = (
            float(df["high"].iloc[upper_indices[-1]]) if len(upper_indices) else None
        )
        lower_fractal = (
            float(df["low"].iloc[lower_indices[-1]]) if len(lower_indices) else None
        )

        current = df.iloc[-1]
        ema20 = float(current["ema20"])
        ema50 = float(current["ema50"])
        rsi = float(current["rsi"])

        if not all(np.isfinite(value) for value in [ema20, ema50, rsi]):
            raise ValueError("Indicator calculation incomplete.")

        if ema20 > ema50:
            trend = "BULLISH"
        elif ema20 < ema50:
            trend = "BEARISH"
        else:
            trend = "NEUTRAL"

        # Keep the original result schema stable for existing production code.
        return {
            "price": float(current["close"]),
            "ema20": ema20,
            "ema50": ema50,
            "rsi": rsi,
            "trend": trend,
            "upper_fractal": upper_fractal,
            "lower_fractal": lower_fractal,
            "candles_analyzed": len(df),
        }

    @classmethod
    def analyze_extended(cls, candles):
        """Return original indicators plus three research-only additions."""
        df = cls.validate_candles(candles)
        base = cls.analyze(df)
        adx = cls.calculate_adx(df, 14)
        macd_line, macd_signal, macd_histogram = cls.calculate_macd(df["close"])
        bb_lower, bb_middle, bb_upper = cls.calculate_bollinger_bands(
            df["close"], period=20, deviations=2.0
        )

        extended = {
            "adx14": adx.iloc[-1],
            "macd": macd_line.iloc[-1],
            "macd_signal": macd_signal.iloc[-1],
            "macd_histogram": macd_histogram.iloc[-1],
            "bollinger_lower": bb_lower.iloc[-1],
            "bollinger_middle": bb_middle.iloc[-1],
            "bollinger_upper": bb_upper.iloc[-1],
        }
        if not all(np.isfinite(float(value)) for value in extended.values()):
            raise ValueError("Extended indicator calculation incomplete.")

        base.update({key: float(value) for key, value in extended.items()})
        return base

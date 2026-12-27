"""
SPECTRA-AI Expiration Engine

Evaluates binary-option signal outcomes at different expiry periods.

Assumptions:
- Candle timestamps represent candle opening times.
- A signal is generated at the close of a candle.
- Entry occurs at the next candle's opening price.
- Exit occurs at the close of the candle ending at the expiry time.
- Exact expiry alignment is required. No price interpolation is used.

This module is for historical research and signal evaluation.
It does not place trades.
"""

from dataclasses import dataclass, asdict
from typing import Optional, Iterable
import pandas as pd


EXPIRATION_SECONDS = {
    "30s": 30,
    "1m": 60,
    "2m": 120,
    "3m": 180,
    "5m": 300,
}


@dataclass
class ExpirationResult:
    signal: str
    expiration: str
    status: str
    entry_time: Optional[str] = None
    expiry_time: Optional[str] = None
    entry_price: Optional[float] = None
    exit_price: Optional[float] = None
    price_change: Optional[float] = None
    price_change_percent: Optional[float] = None
    result: Optional[str] = None
    reason: Optional[str] = None

    def to_dict(self):
        return asdict(self)


class ExpirationEngine:
    def __init__(self):
        self.expirations = EXPIRATION_SECONDS.copy()

    @staticmethod
    def _prepare_candles(candles: pd.DataFrame) -> pd.DataFrame:
        required = {"timestamp", "open", "high", "low", "close"}

        if not isinstance(candles, pd.DataFrame):
            raise TypeError("candles must be a pandas DataFrame")

        missing = required - set(candles.columns)

        if missing:
            raise ValueError(
                f"Missing candle columns: {', '.join(sorted(missing))}"
            )

        data = candles.copy()

        data["timestamp"] = pd.to_datetime(
            data["timestamp"],
            utc=True,
            errors="coerce"
        )

        for column in ("open", "high", "low", "close"):
            data[column] = pd.to_numeric(
                data[column],
                errors="coerce"
            )

        data = data.dropna(
            subset=["timestamp", "open", "high", "low", "close"]
        )

        data = data.sort_values("timestamp")
        data = data.drop_duplicates(
            subset=["timestamp"],
            keep="last"
        )

        if data.empty:
            raise ValueError("No valid candles supplied")

        if (data[["open", "high", "low", "close"]] <= 0).any().any():
            raise ValueError("Candle prices must be greater than zero")

        invalid = (
            (data["high"] < data["low"])
            | (data["high"] < data["open"])
            | (data["high"] < data["close"])
            | (data["low"] > data["open"])
            | (data["low"] > data["close"])
        )

        if invalid.any():
            raise ValueError("Invalid OHLC candle detected")

        return data.reset_index(drop=True)

    @staticmethod
    def _parse_signal_time(signal_time) -> pd.Timestamp:
        timestamp = pd.to_datetime(
            signal_time,
            utc=True,
            errors="coerce"
        )

        if pd.isna(timestamp):
            raise ValueError("Invalid signal timestamp")

        return timestamp

    def evaluate(
        self,
        candles: pd.DataFrame,
        signal: str,
        signal_time,
        expiration: str,
        candle_seconds: int = 60,
    ) -> ExpirationResult:

        signal = signal.upper().strip()

        if signal not in {"BUY", "SELL"}:
            raise ValueError("Signal must be BUY or SELL")

        if expiration not in self.expirations:
            raise ValueError(
                f"Unsupported expiration: {expiration}"
            )

        if candle_seconds <= 0:
            raise ValueError("candle_seconds must be positive")

        data = self._prepare_candles(candles)
        signal_timestamp = self._parse_signal_time(signal_time)

        duration = self.expirations[expiration]

        entry_time = signal_timestamp
        expiry_time = entry_time + pd.Timedelta(seconds=duration)

        # The signal must be generated at a candle boundary.
        # The entry is the opening price of the next candle.
        entry_rows = data[data["timestamp"] == entry_time]

        if entry_rows.empty:
            return ExpirationResult(
                signal=signal,
                expiration=expiration,
                status="UNAVAILABLE",
                reason="No candle begins at the signal timestamp."
            )

        entry_candle = entry_rows.iloc[0]
        entry_price = float(entry_candle["open"])

        # The exit candle must end exactly at the expiry timestamp.
        exit_candle_time = expiry_time - pd.Timedelta(
            seconds=candle_seconds
        )

        exit_rows = data[
            data["timestamp"] == exit_candle_time
        ]

        if exit_rows.empty:
            return ExpirationResult(
                signal=signal,
                expiration=expiration,
                status="UNAVAILABLE",
                entry_time=entry_time.isoformat(),
                expiry_time=expiry_time.isoformat(),
                entry_price=entry_price,
                reason=(
                    "Exact expiry candle is unavailable. "
                    "More granular or complete market data is required."
                )
            )

        exit_candle = exit_rows.iloc[0]
        exit_price = float(exit_candle["close"])

        change = exit_price - entry_price

        change_percent = (
            (change / entry_price) * 100
            if entry_price else None
        )

        if exit_price == entry_price:
            outcome = "PUSH"

        elif signal == "BUY":
            outcome = "WIN" if exit_price > entry_price else "LOSS"

        else:
            outcome = "WIN" if exit_price < entry_price else "LOSS"

        return ExpirationResult(
            signal=signal,
            expiration=expiration,
            status="EVALUATED",
            entry_time=entry_time.isoformat(),
            expiry_time=expiry_time.isoformat(),
            entry_price=entry_price,
            exit_price=exit_price,
            price_change=change,
            price_change_percent=change_percent,
            result=outcome,
            reason="Exact entry and expiry prices found."
        )

    def evaluate_all(
        self,
        candles: pd.DataFrame,
        signal: str,
        signal_time,
        candle_seconds: int = 60,
    ) -> list[dict]:

        results = []

        for expiration in self.expirations:
            result = self.evaluate(
                candles=candles,
                signal=signal,
                signal_time=signal_time,
                expiration=expiration,
                candle_seconds=candle_seconds,
            )

            results.append(result.to_dict())

        return results

    @staticmethod
    def summarize(results: Iterable[dict]) -> dict:
        results = list(results)

        wins = sum(
            item.get("result") == "WIN"
            for item in results
        )

        losses = sum(
            item.get("result") == "LOSS"
            for item in results
        )

        pushes = sum(
            item.get("result") == "PUSH"
            for item in results
        )

        evaluated = wins + losses + pushes

        win_rate = (
            wins / (wins + losses) * 100
            if wins + losses > 0
            else None
        )

        return {
            "total": len(results),
            "evaluated": evaluated,
            "wins": wins,
            "losses": losses,
            "pushes": pushes,
            "unavailable": len(results) - evaluated,
            "win_rate_percent": (
                round(win_rate, 2)
                if win_rate is not None
                else None
            ),
        }
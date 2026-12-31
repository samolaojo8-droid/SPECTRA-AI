import pandas as pd
import numpy as np

from engine.indicators import IndicatorEngine
from engine.strategy import StrategyEngine
from engine.expiration import ExpirationEngine
from research.trade_autopsy import build_trade_snapshot


class Backtester:

    def __init__(
        self,
        minimum_history=60,
        minimum_score=80,
        strategy_engine=None,
        extended_indicators=False,
    ):
        self.minimum_history = minimum_history
        self.minimum_score = minimum_score

        self.indicators = IndicatorEngine()
        self.strategy = strategy_engine or StrategyEngine()
        self.extended_indicators = bool(extended_indicators)
        self.expiration = ExpirationEngine()

    @staticmethod
    def prepare_data(candles):

        df = pd.DataFrame(candles)

        required = [
            "time", "open", "high", "low", "close"
        ]

        if not all(c in df.columns for c in required):
            raise ValueError("Missing candle columns.")

        df["time"] = pd.to_numeric(
            df["time"], errors="coerce"
        )

        for column in ["open", "high", "low", "close"]:
            df[column] = pd.to_numeric(
                df[column], errors="coerce"
            )

        if df[required].isna().any().any():
            raise ValueError("Invalid historical data.")

        if not np.isfinite(
            df[["open", "high", "low", "close"]].to_numpy()
        ).all():
            raise ValueError("Non-finite candle values.")

        df = df.sort_values("time")
        df = df.drop_duplicates(
            subset=["time"], keep=False
        )

        df = df.reset_index(drop=True)

        if len(df) < 100:
            raise ValueError(
                "At least 100 historical candles are required."
            )

        if (df["time"].diff().dropna() <= 0).any():
            raise ValueError("Invalid timestamp ordering.")

        if (
            (df["high"] < df[["open", "close"]].max(axis=1)).any()
            or (df["low"] > df[["open", "close"]].min(axis=1)).any()
            or (df["high"] < df["low"]).any()
        ):
            raise ValueError("Invalid OHLC relationships.")

        return df

    def run(
        self,
        candles,
        symbol,
        market,
        timeframe_seconds=60,
    ):

        df = self.prepare_data(candles)

        if timeframe_seconds <= 0:
            raise ValueError("Invalid timeframe.")

        # Reject gaps instead of silently treating missing
        # intervals as continuous market history.

        differences = df["time"].diff().dropna()

        if not (differences == timeframe_seconds).all():
            raise ValueError(
                "Historical data contains missing or irregular candles. "
                "Repair the dataset before backtesting."
            )

        records = []

        for index in range(
            self.minimum_history,
            len(df) - 1,
        ):

            # Only candles available at this historical moment.
            history = df.iloc[:index + 1].copy()

            candle_data = history[
                ["open", "high", "low", "close"]
            ].to_dict("records")

            try:

                indicator_data = (
                    self.indicators.analyze_extended(candle_data)
                    if self.extended_indicators
                    else self.indicators.analyze(candle_data)
                )

                decision = self.strategy.analyze(
                    candle_data,
                    indicator_data,
                )

            except (ValueError, KeyError, TypeError):
                continue

            if decision["signal"] not in ("BUY", "SELL"):
                continue

            if decision["score"] < self.minimum_score:
                continue

            signal_time = int(
                df.iloc[index + 1]["time"]
            )

            # Expiration evaluation uses the full dataset
            # ONLY after the historical decision is made.
            # Future prices never enter indicator calculation.

            expiry_data = df.copy()

            expiry_data["timestamp"] = pd.to_datetime(
                expiry_data["time"],
                unit="s",
                utc=True,
            )

            # The project’s primary strategy is defined for a one-minute
            # chart with a one-minute expiration. Evaluate exactly that
            # horizon; do not create correlated multi-expiry observations.
            expiry_result = self.expiration.evaluate(
                candles=expiry_data,
                signal=decision["signal"],
                signal_time=pd.to_datetime(
                    signal_time,
                    unit="s",
                    utc=True,
                ),
                expiration="1m",
                candle_seconds=timeframe_seconds,
            )
            expiry_results = [expiry_result.to_dict()]

            for outcome in expiry_results:

                records.append({
                    "symbol": symbol,
                    "market": market,
                    "signal": decision["signal"],
                    "score": decision["score"],
                    "signal_time": signal_time,
                    "expiration": outcome["expiration"],
                    "result": outcome["result"],
                    "entry_price": outcome["entry_price"],
                    "exit_price": outcome["exit_price"],
                    "status": outcome["status"],
                    "diagnostics": build_trade_snapshot(
                        candle_data, indicator_data, decision
                    ),
                })

        return {
            "symbol": symbol,
            "market": market,
            "candles_tested": len(df),
            "signals_generated": len({
                (r["signal_time"], r["signal"])
                for r in records
            }),
            "results": records,
            "statistics": self.statistics(records),
        }

    @staticmethod
    def statistics(records):

        df = pd.DataFrame(records)

        if df.empty:
            return {
                "total": 0,
                "message": "No qualifying signals found.",
                "expirations": {},
            }

        expiration_stats = {}

        for expiration in sorted(
            df["expiration"].unique()
        ):

            subset = df[
                df["expiration"] == expiration
            ]

            wins = int(
                (subset["result"] == "WIN").sum()
            )

            losses = int(
                (subset["result"] == "LOSS").sum()
            )

            pushes = int(
                (subset["result"] == "PUSH").sum()
            )

            unavailable = int(
                (subset["status"] != "EVALUATED").sum()
            )

            evaluated = wins + losses + pushes

            decisive = wins + losses

            win_rate = (
                wins / decisive * 100
                if decisive else None
            )

            expiration_stats[expiration] = {
                "total": len(subset),
                "wins": wins,
                "losses": losses,
                "pushes": pushes,
                "unavailable": unavailable,
                "win_rate": (
                    round(win_rate, 2)
                    if win_rate is not None
                    else None
                ),
                "evaluated": evaluated,
            }

        return {
            "total": len(df),
            "expirations": expiration_stats,
        }
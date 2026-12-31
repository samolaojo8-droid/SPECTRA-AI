"""
SPECTRA-AI Candle Repository.

Persistent storage for market candles marked complete.

For live data, "complete" is inferred by SPECTRA from observed ticks, not
confirmed by the provider (see data.live_stream).

Supports:
- SQLite
- PostgreSQL
- NORMAL and OTC markets
- Multiple symbols and timeframes
- Duplicate candle prevention
- Historical candle retrieval
- Batch candle storage

This module does not execute trades.
"""

import logging
import math

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
    select,
    delete,
    func,
)

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as postgresql_insert

from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    sessionmaker,
)

from sqlalchemy.engine import Engine

from config import config


logger = logging.getLogger("SPECTRA.CANDLE_REPOSITORY")


class RepositoryError(Exception):
    """Raised when candle persistence fails."""


class InvalidCandleError(RepositoryError):
    """Raised when a candle fails validation before storage."""


class Base(DeclarativeBase):
    pass


class MarketCandle(Base):

    __tablename__ = "market_candles"

    __table_args__ = (
        UniqueConstraint(
            "symbol",
            "market",
            "timeframe",
            "time",
            name="uq_market_candle_identity",
        ),
        CheckConstraint(
            "high >= low",
            name="ck_candle_high_low",
        ),
        CheckConstraint(
            "high >= open AND high >= close",
            name="ck_candle_high",
        ),
        CheckConstraint(
            "low <= open AND low <= close",
            name="ck_candle_low",
        ),
        Index(
            "ix_candles_symbol_market_time",
            "symbol",
            "market",
            "time",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    symbol: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    market: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    timeframe: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
    )

    time: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    open: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    high: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    low: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    close: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )

    volume: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
    )

    provider: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default="UNKNOWN",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )


class CandleRepository:

    TIMEFRAMES = {
        "5s": 5,
        "15s": 15,
        "30s": 30,
        "1m": 60,
        "2m": 120,
        "3m": 180,
        "5m": 300,
    }

    VALID_MARKETS = {"NORMAL", "OTC"}

    def __init__(
        self,
        database_url: Optional[str] = None,
        engine: Optional[Engine] = None,
    ):

        self.database_url = (
            database_url or config.DATABASE_URL
        )

        if not isinstance(self.database_url, str):
            raise ValueError(
                "Database URL must be a string."
            )

        if not self.database_url.strip():
            raise ValueError(
                "Database URL cannot be empty."
            )

        self.engine = engine

        if self.engine is None:

            engine_options = {
                "pool_pre_ping": True,
            }

            if self.database_url.startswith("sqlite"):
                engine_options["connect_args"] = {
                    "check_same_thread": False,
                }

            self.engine = create_engine(
                self.database_url,
                **engine_options,
            )

        self.Session = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
        )

        if self.engine.dialect.name not in {
            "sqlite",
            "postgresql",
        }:
            raise RepositoryError(
                "Unsupported database dialect. "
                "Only SQLite and PostgreSQL are supported."
            )

        try:

            Base.metadata.create_all(self.engine)

        except Exception as exc:

            logger.exception(
                "Unable to initialize candle database."
            )

            raise RepositoryError(
                "Candle database initialization failed."
            ) from exc

    @staticmethod
    def _validate_market(market: Any) -> str:

        if not isinstance(market, str):
            raise ValueError(
                "Market must be a string."
            )

        market = market.strip().upper()

        if market not in CandleRepository.VALID_MARKETS:
            raise ValueError(
                "Market must be NORMAL or OTC."
            )

        return market

    @staticmethod
    def _validate_symbol(symbol: Any) -> str:

        if not isinstance(symbol, str):
            raise ValueError(
                "Symbol must be a string."
            )

        symbol = symbol.strip().upper()

        if not symbol:
            raise ValueError(
                "Symbol cannot be empty."
            )

        if len(symbol) > 40:
            raise ValueError(
                "Symbol is too long."
            )

        return symbol

    @staticmethod
    def _validate_timeframe(timeframe: Any) -> str:

        if not isinstance(timeframe, str):
            raise ValueError(
                "Timeframe must be a string."
            )

        timeframe = timeframe.strip().lower()

        if timeframe not in CandleRepository.TIMEFRAMES:
            raise ValueError(
                f"Unsupported timeframe: {timeframe}"
            )

        return timeframe

    @staticmethod
    def _validate_timestamp(timestamp: Any) -> int:

        if isinstance(timestamp, bool) or not isinstance(
            timestamp, int
        ):
            raise ValueError(
                "Candle timestamp must be an integer."
            )

        if timestamp <= 0:
            raise ValueError(
                "Candle timestamp must be positive."
            )

        return timestamp

    @staticmethod
    def _validate_number(
        value: Any,
        field: str,
    ) -> float:

        if isinstance(value, bool):
            raise ValueError(
                f"{field} is invalid."
            )

        try:
            number = float(value)

        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"{field} must be numeric."
            ) from exc

        if not math.isfinite(number) or number <= 0:
            raise ValueError(
                f"{field} must be positive and finite."
            )

        return number

    @staticmethod
    def _normalize_candle(
        candle: dict[str, Any],
        provider: str = "UNKNOWN",
    ) -> dict[str, Any]:

        if not isinstance(candle, dict):
            raise ValueError(
                "Candle must be a dictionary."
            )

        if candle.get("complete") is not True:
            raise ValueError(
                "Only completed candles can be stored."
            )

        symbol = CandleRepository._validate_symbol(
            candle.get("symbol")
        )

        market = CandleRepository._validate_market(
            candle.get("market")
        )

        timeframe = CandleRepository._validate_timeframe(
            candle.get("timeframe")
        )

        timestamp = CandleRepository._validate_timestamp(
            candle.get("time")
        )

        interval = CandleRepository.TIMEFRAMES[timeframe]

        if timestamp % interval != 0:
            raise ValueError(
                "Candle timestamp is not aligned to its timeframe."
            )

        open_price = CandleRepository._validate_number(
            candle.get("open"),
            "Open",
        )

        high_price = CandleRepository._validate_number(
            candle.get("high"),
            "High",
        )

        low_price = CandleRepository._validate_number(
            candle.get("low"),
            "Low",
        )

        close_price = CandleRepository._validate_number(
            candle.get("close"),
            "Close",
        )

        if high_price < low_price:
            raise ValueError(
                "High cannot be below low."
            )

        if high_price < max(open_price, close_price):
            raise ValueError(
                "High cannot be below open or close."
            )

        if low_price > min(open_price, close_price):
            raise ValueError(
                "Low cannot be above open or close."
            )

        volume = candle.get("volume", 0)

        if (
            isinstance(volume, bool)
            or not isinstance(volume, int)
            or volume < 0
        ):
            raise ValueError(
                "Volume must be a non-negative integer."
            )

        if not isinstance(provider, str) or not provider.strip():
            raise ValueError(
                "Provider must be a valid string."
            )

        return {
            "symbol": symbol,
            "market": market,
            "timeframe": timeframe,
            "time": timestamp,
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
            "volume": volume,
            "provider": provider.strip().upper()[:50],
        }

    def _insert_candle_if_absent(
        self,
        session,
        candle: dict[str, Any],
    ) -> tuple[bool, int]:

        """
        Atomically insert a candle if its identity does not exist.

        Returns:
            (True, id): A new candle was inserted.
            (False, id): The candle already existed.
        """

        dialect = self.engine.dialect.name

        if dialect == "sqlite":

            statement = sqlite_insert(
                MarketCandle
            ).values(**candle)

        elif dialect == "postgresql":

            statement = postgresql_insert(
                MarketCandle
            ).values(**candle)

        else:

            raise RepositoryError(
                "Unsupported database dialect."
            )

        statement = (
            statement
            .on_conflict_do_nothing(
                index_elements=[
                    MarketCandle.symbol,
                    MarketCandle.market,
                    MarketCandle.timeframe,
                    MarketCandle.time,
                ]
            )
            .returning(MarketCandle.id)
        )

        inserted_id = session.execute(
            statement
        ).scalar_one_or_none()

        if inserted_id is not None:
            return True, inserted_id

        existing_statement = select(
            MarketCandle.id
        ).where(
            MarketCandle.symbol == candle["symbol"],
            MarketCandle.market == candle["market"],
            MarketCandle.timeframe == candle["timeframe"],
            MarketCandle.time == candle["time"],
        )

        existing_id = session.scalar(
            existing_statement
        )

        if existing_id is None:
            raise RepositoryError(
                "Candle conflict occurred, but the existing "
                "candle could not be retrieved."
            )

        return False, existing_id

    def save_candle(
        self,
        candle: dict[str, Any],
        provider: str = "UNKNOWN",
    ) -> dict[str, Any]:

        try:

            normalized = self._normalize_candle(
                candle,
                provider,
            )

        except (ValueError, TypeError) as exc:

            raise InvalidCandleError(
                str(exc)
            ) from exc

        try:

            with self.Session() as session:

                inserted, candle_id = (
                    self._insert_candle_if_absent(
                        session,
                        normalized,
                    )
                )

                session.commit()

                if not inserted:

                    return {
                        "status": "DUPLICATE",
                        "id": candle_id,
                        "symbol": normalized["symbol"],
                        "time": normalized["time"],
                    }

                return {
                    "status": "SUCCESS",
                    "id": candle_id,
                    "symbol": normalized["symbol"],
                    "market": normalized["market"],
                    "timeframe": normalized["timeframe"],
                    "time": normalized["time"],
                }

        except RepositoryError:
            raise

        except Exception as exc:

            logger.exception(
                "Candle storage failed."
            )

            raise RepositoryError(
                "Unable to save market candle."
            ) from exc

    def save_candles(
        self,
        candles: list[dict[str, Any]],
        provider: str = "UNKNOWN",
    ) -> dict[str, Any]:

        if not isinstance(candles, list):
            raise RepositoryError(
                "Candles must be a list."
            )

        try:

            normalized = [
                self._normalize_candle(candle, provider)
                for candle in candles
            ]

        except (ValueError, TypeError) as exc:

            raise InvalidCandleError(
                str(exc)
            ) from exc

        saved = 0
        duplicates = 0

        try:

            with self.Session() as session:

                for candle in normalized:

                    inserted, _ = (
                        self._insert_candle_if_absent(
                            session,
                            candle,
                        )
                    )

                    if inserted:
                        saved += 1

                    else:
                        duplicates += 1

                session.commit()

            return {
                "status": "SUCCESS",
                "saved": saved,
                "duplicates": duplicates,
                "total": len(normalized),
            }

        except RepositoryError:
            raise

        except Exception as exc:

            logger.exception(
                "Batch candle storage failed."
            )

            raise RepositoryError(
                "Unable to save candle batch."
            ) from exc

    def get_candles(
        self,
        symbol: str,
        market: str = "NORMAL",
        timeframe: str = "1m",
        limit: int = 300,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ) -> list[dict[str, Any]]:

        symbol = self._validate_symbol(symbol)
        market = self._validate_market(market)
        timeframe = self._validate_timeframe(timeframe)

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit <= 0
            or limit > 10000
        ):
            raise ValueError(
                "Limit must be between 1 and 10000."
            )

        if start_time is not None:
            start_time = self._validate_timestamp(
                start_time
            )

        if end_time is not None:
            end_time = self._validate_timestamp(
                end_time
            )

        if (
            start_time is not None
            and end_time is not None
            and start_time > end_time
        ):
            raise ValueError(
                "Start time cannot exceed end time."
            )

        try:

            with self.Session() as session:

                statement = select(MarketCandle).where(
                    MarketCandle.symbol == symbol,
                    MarketCandle.market == market,
                    MarketCandle.timeframe == timeframe,
                )

                if start_time is not None:
                    statement = statement.where(
                        MarketCandle.time >= start_time
                    )

                if end_time is not None:
                    statement = statement.where(
                        MarketCandle.time <= end_time
                    )

                statement = (
                    statement
                    .order_by(MarketCandle.time.desc())
                    .limit(limit)
                )

                records = session.scalars(
                    statement
                ).all()

                results = []

                for record in reversed(records):

                    results.append({
                        "symbol": record.symbol,
                        "market": record.market,
                        "timeframe": record.timeframe,
                        "time": record.time,
                        "open": record.open,
                        "high": record.high,
                        "low": record.low,
                        "close": record.close,
                        "volume": record.volume,
                        "complete": True,
                        "provider": record.provider,
                    })

                return results

        except Exception as exc:

            logger.exception(
                "Historical candle retrieval failed."
            )

            raise RepositoryError(
                "Unable to retrieve market candles."
            ) from exc

    def count_candles(
        self,
        symbol: Optional[str] = None,
        market: Optional[str] = None,
        timeframe: Optional[str] = None,
    ) -> int:

        statement = select(
            func.count(MarketCandle.id)
        )

        if symbol is not None:
            statement = statement.where(
                MarketCandle.symbol
                == self._validate_symbol(symbol)
            )

        if market is not None:
            statement = statement.where(
                MarketCandle.market
                == self._validate_market(market)
            )

        if timeframe is not None:
            statement = statement.where(
                MarketCandle.timeframe
                == self._validate_timeframe(timeframe)
            )

        try:

            with self.Session() as session:
                return session.scalar(statement) or 0

        except Exception as exc:

            logger.exception(
                "Candle count failed."
            )

            raise RepositoryError(
                "Unable to count stored candles."
            ) from exc

    def delete_candles(
        self,
        symbol: Optional[str] = None,
        market: Optional[str] = None,
        timeframe: Optional[str] = None,
    ) -> int:

        if (
            symbol is None
            and market is None
            and timeframe is None
        ):
            raise ValueError(
                "At least one deletion filter is required."
            )

        statement = delete(MarketCandle)

        if symbol is not None:
            symbol = self._validate_symbol(symbol)

            statement = statement.where(
                MarketCandle.symbol == symbol
            )

        if market is not None:
            market = self._validate_market(market)

            statement = statement.where(
                MarketCandle.market == market
            )

        if timeframe is not None:
            timeframe = self._validate_timeframe(timeframe)

            statement = statement.where(
                MarketCandle.timeframe == timeframe
            )

        try:

            with self.Session() as session:

                result = session.execute(statement)
                session.commit()

                return result.rowcount or 0

        except Exception as exc:

            logger.exception(
                "Candle deletion failed."
            )

            raise RepositoryError(
                "Unable to delete stored candles."
            ) from exc

    def close(self) -> None:

        if self.engine is not None:
            self.engine.dispose()
import math
import os
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, DateTime, Float, Index,
    Integer, String, UniqueConstraint, create_engine,
    select, func
)
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, mapped_column, sessionmaker
)


class Base(DeclarativeBase):
    pass


class MarketCandle(Base):

    __tablename__ = "market_candles"

    __table_args__ = (
        UniqueConstraint(
            "market", "symbol", "timeframe", "timestamp",
            name="uq_market_candle"
        ),
        Index(
            "ix_candles_lookup",
            "market", "symbol", "timeframe", "timestamp"
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer, primary_key=True
    )

    market: Mapped[str] = mapped_column(
        String(16), nullable=False
    )

    symbol: Mapped[str] = mapped_column(
        String(64), nullable=False
    )

    timeframe: Mapped[str] = mapped_column(
        String(8), nullable=False
    )

    timestamp: Mapped[int] = mapped_column(
        BigInteger, nullable=False
    )

    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)

    tick_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )

    source: Mapped[str] = mapped_column(
        String(64), nullable=False
    )

    validated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )


class MarketStore:

    def __init__(self, database_url=None):

        url = database_url or os.getenv(
            "DATABASE_URL", "sqlite:///spectra.db"
        )

        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[11:]

        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[13:]

        self.engine = create_engine(
            url,
            pool_pre_ping=True,
            connect_args=(
                {"check_same_thread": False}
                if url.startswith("sqlite")
                else {}
            ),
        )

        self.Session = sessionmaker(
            bind=self.engine,
            expire_on_commit=False
        )

        Base.metadata.create_all(self.engine)

    @staticmethod
    def validate(candle):

        required = [
            "market", "symbol", "timeframe", "time",
            "open", "high", "low", "close"
        ]

        if any(key not in candle for key in required):
            raise ValueError("Missing candle fields.")

        market = str(candle["market"]).upper()

        if market not in ("OTC", "NORMAL"):
            raise ValueError("Invalid market type.")

        prices = {
            key: float(candle[key])
            for key in ("open", "high", "low", "close")
        }

        if not all(
            math.isfinite(v) and v > 0
            for v in prices.values()
        ):
            raise ValueError("Invalid candle prices.")

        if (
            prices["low"] > min(prices["open"], prices["close"])
            or prices["high"] < max(prices["open"], prices["close"])
            or prices["low"] > prices["high"]
        ):
            raise ValueError("Invalid OHLC relationships.")

        return {
            "market": market,
            "symbol": str(candle["symbol"]),
            "timeframe": str(candle["timeframe"]),
            "timestamp": int(candle["time"]),
            **prices,
            "tick_count": int(candle.get("tick_count", 0)),
            "source": str(candle.get("source", "unknown")),
            "validated": bool(candle.get("validated", False)),
        }

    def save_candles(self, candles):

        rows = [self.validate(c) for c in candles]

        saved = 0

        with self.Session.begin() as session:

            for row in rows:

                existing = session.scalar(
                    select(MarketCandle).where(
                        MarketCandle.market == row["market"],
                        MarketCandle.symbol == row["symbol"],
                        MarketCandle.timeframe == row["timeframe"],
                        MarketCandle.timestamp == row["timestamp"],
                    )
                )

                if existing is None:
                    session.add(MarketCandle(**row))

                else:
                    for key, value in row.items():
                        setattr(existing, key, value)

                saved += 1

        return saved

    def get_candles(
        self,
        market,
        symbol,
        timeframe,
        limit=300,
        before=None,
        validated_only=False
    ):

        if not 1 <= limit <= 10000:
            raise ValueError("Invalid candle limit.")

        query = select(MarketCandle).where(
            MarketCandle.market == market.upper(),
            MarketCandle.symbol == symbol,
            MarketCandle.timeframe == timeframe,
        )

        if before is not None:
            query = query.where(
                MarketCandle.timestamp < int(before)
            )

        if validated_only:
            query = query.where(
                MarketCandle.validated.is_(True)
            )

        query = (
            query.order_by(MarketCandle.timestamp.desc())
            .limit(limit)
        )

        with self.Session() as session:
            records = session.scalars(query).all()

        return [
            {
                "market": x.market,
                "symbol": x.symbol,
                "timeframe": x.timeframe,
                "time": x.timestamp,
                "open": x.open,
                "high": x.high,
                "low": x.low,
                "close": x.close,
                "tick_count": x.tick_count,
                "source": x.source,
                "validated": x.validated,
            }
            for x in reversed(records)
        ]

    def count_candles(self, market=None):

        query = select(
            func.count()
        ).select_from(MarketCandle)

        if market:
            query = query.where(
                MarketCandle.market == market.upper()
            )

        with self.Session() as session:
            return session.scalar(query) or 0

    def close(self):
        self.engine.dispose()
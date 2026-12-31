"""Persistent, read-only record of SPECTRA research signals.

Records are observations, not trade instructions or broker orders. Outcomes remain
UNVERIFIED until independently confirmed from matching Pocket Option DEMO data.
"""
import math
import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class SignalBase(DeclarativeBase):
    pass


class SignalRecord(SignalBase):
    __tablename__ = "signal_history_records"
    __table_args__ = (
        Index("ix_signal_history_chat_created", "chat_id", "created_at"),
        Index("ix_signal_history_market_created", "market", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    market: Mapped[str] = mapped_column(String(10), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(10), nullable=False)
    expiration: Mapped[str] = mapped_column(String(10), nullable=False)
    payout_percent: Mapped[float] = mapped_column(Float, nullable=False)
    reference_price: Mapped[float] = mapped_column(Float, nullable=False)
    quote_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    planned_entry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    planned_expiry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    expiry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome: Mapped[str] = mapped_column(String(24), nullable=False, default="UNVERIFIED")
    verification_note: Mapped[str] = mapped_column(Text, nullable=False, default="Awaiting matching Pocket Option DEMO entry and expiry prices.")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class SignalHistoryRepository:
    """SQLite/PostgreSQL persistence for research signal records."""

    def __init__(self, database_url: str | None = None, engine=None):
        url = database_url or os.getenv("DATABASE_URL") or "sqlite:///spectra.db"
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        self.engine = engine or create_engine(
            url,
            pool_pre_ping=True,
            connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
        )
        if self.engine.dialect.name not in {"sqlite", "postgresql"}:
            raise ValueError("Signal history supports SQLite and PostgreSQL only.")
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        SignalBase.metadata.create_all(self.engine)

    @staticmethod
    def _positive(value, field):
        if isinstance(value, bool):
            raise ValueError(f"{field} must be a positive finite number.")
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{field} must be a positive finite number.") from exc
        if not math.isfinite(result) or result <= 0:
            raise ValueError(f"{field} must be a positive finite number.")
        return result

    def record_signal(self, *, chat_id, symbol, market, direction, timeframe,
                      expiration, payout_percent, reference_price, quote_timestamp,
                      planned_entry_at, planned_expiry_at, signal_id=None):
        market = str(market).strip().upper()
        direction = str(direction).strip().upper()
        symbol = str(symbol).strip().upper()
        if market not in {"NORMAL", "OTC"}:
            raise ValueError("Market must be NORMAL or OTC.")
        if direction not in {"BUY", "SELL"}:
            raise ValueError("Direction must be BUY or SELL.")
        if not symbol or len(symbol) > 40:
            raise ValueError("Invalid symbol.")
        payout = float(payout_percent)
        if not math.isfinite(payout) or not 0 <= payout <= 100:
            raise ValueError("Payout must be between 0 and 100.")
        times = [quote_timestamp, planned_entry_at, planned_expiry_at]
        if any(not isinstance(value, datetime) or value.tzinfo is None for value in times):
            raise ValueError("Signal timestamps must be timezone-aware datetimes.")
        if planned_expiry_at <= planned_entry_at:
            raise ValueError("Planned expiry must be after planned entry.")
        record = SignalRecord(
            signal_id=str(signal_id or uuid.uuid4()),
            chat_id=str(chat_id),
            symbol=symbol,
            market=market,
            direction=direction,
            timeframe=str(timeframe),
            expiration=str(expiration),
            payout_percent=payout,
            reference_price=self._positive(reference_price, "Reference price"),
            quote_timestamp=quote_timestamp,
            planned_entry_at=planned_entry_at,
            planned_expiry_at=planned_expiry_at,
            outcome="UNVERIFIED",
            verification_note="Reference quote only. Actual entry and expiry prices have not been independently verified.",
        )
        with self.Session.begin() as session:
            session.add(record)
        return record

    def recent(self, *, chat_id, limit=10):
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            raise ValueError("Limit must be between 1 and 50.")
        with self.Session() as session:
            return list(session.scalars(
                select(SignalRecord)
                .where(SignalRecord.chat_id == str(chat_id))
                .order_by(SignalRecord.created_at.desc(), SignalRecord.id.desc())
                .limit(limit)
            ).all())

    def close(self):
        self.engine.dispose()

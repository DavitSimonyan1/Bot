"""Database models."""
from datetime import datetime
from enum import Enum
from typing import Optional, List

from sqlalchemy import (
    BigInteger, String, Integer, Float, Boolean,
    DateTime, ForeignKey, Text, Enum as SQLEnum
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class PredictionTier(str, Enum):
    """Tier of the prediction (free trial or paid)."""
    FREE = "free"          # 1.5 - 2.0
    REFERRAL_BONUS = "ref" # 1.5 - 2.0 (bonus from referrals)
    TIER_1 = "tier_1"      # 3 - 5  ($12)
    TIER_2 = "tier_2"      # 5 - 10 ($40)
    TIER_3 = "tier_3"      # 20 - 50 ($100)


class PredictionStatus(str, Enum):
    PENDING = "pending"
    WON = "won"
    LOST = "lost"
    REFUNDED = "refunded"
    CANCELLED = "cancelled"


class PaymentStatus(str, Enum):
    AWAITING = "awaiting"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"
    FAILED = "failed"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[Optional[str]] = mapped_column(String(64))
    first_name: Mapped[Optional[str]] = mapped_column(String(128))
    language_code: Mapped[Optional[str]] = mapped_column(String(8))

    agreed_to_terms: Mapped[bool] = mapped_column(Boolean, default=False)
    used_free_trial: Mapped[bool] = mapped_column(Boolean, default=False)
    bonus_predictions: Mapped[int] = mapped_column(Integer, default=0)  # earned via referrals

    referrer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    referral_code: Mapped[str] = mapped_column(String(32), unique=True, index=True)

    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    referrer: Mapped[Optional["User"]] = relationship("User", remote_side=[id], backref="referrals")
    predictions: Mapped[List["UserPrediction"]] = relationship(back_populates="user")
    payments: Mapped[List["Payment"]] = relationship(back_populates="user")


class Prediction(Base):
    """Generated prediction template (a slip with one or more events)."""
    __tablename__ = "predictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    tier: Mapped[PredictionTier] = mapped_column(SQLEnum(PredictionTier))
    total_coefficient: Mapped[float] = mapped_column(Float)
    status: Mapped[PredictionStatus] = mapped_column(SQLEnum(PredictionStatus), default=PredictionStatus.PENDING)
    description: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    events: Mapped[List["PredictionEvent"]] = relationship(
        back_populates="prediction", cascade="all, delete-orphan"
    )
    user_predictions: Mapped[List["UserPrediction"]] = relationship(back_populates="prediction")


class PredictionEvent(Base):
    """Single event inside a prediction (one match + one market pick)."""
    __tablename__ = "prediction_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    prediction_id: Mapped[int] = mapped_column(ForeignKey("predictions.id"))

    fixture_id: Mapped[Optional[int]] = mapped_column(BigInteger)  # api-football id
    league: Mapped[str] = mapped_column(String(128))
    home_team: Mapped[str] = mapped_column(String(128))
    away_team: Mapped[str] = mapped_column(String(128))
    match_datetime: Mapped[datetime] = mapped_column(DateTime)

    market: Mapped[str] = mapped_column(String(64))    # e.g. "1X2", "Total Goals", "BTTS"
    pick: Mapped[str] = mapped_column(String(64))      # e.g. "Home win", "Over 2.5", "Yes"
    coefficient: Mapped[float] = mapped_column(Float)
    confidence: Mapped[Optional[float]] = mapped_column(Float)  # algorithm-estimated probability

    status: Mapped[PredictionStatus] = mapped_column(SQLEnum(PredictionStatus), default=PredictionStatus.PENDING)
    actual_result: Mapped[Optional[str]] = mapped_column(String(128))

    prediction: Mapped["Prediction"] = relationship(back_populates="events")


class UserPrediction(Base):
    """Link table — which prediction was sent to which user."""
    __tablename__ = "user_predictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    prediction_id: Mapped[int] = mapped_column(ForeignKey("predictions.id"))
    payment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("payments.id"))

    delivered_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    notified_result: Mapped[bool] = mapped_column(Boolean, default=False)

    user: Mapped["User"] = relationship(back_populates="predictions")
    prediction: Mapped["Prediction"] = relationship(back_populates="user_predictions")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

    tier: Mapped[PredictionTier] = mapped_column(SQLEnum(PredictionTier))
    amount_usdt: Mapped[float] = mapped_column(Float)
    expected_amount: Mapped[float] = mapped_column(Float)  # we add tiny unique kopecks for matching

    wallet_address: Mapped[str] = mapped_column(String(64))
    tx_hash: Mapped[Optional[str]] = mapped_column(String(80), unique=True, nullable=True)

    status: Mapped[PaymentStatus] = mapped_column(SQLEnum(PaymentStatus), default=PaymentStatus.AWAITING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    prediction_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    user: Mapped["User"] = relationship(back_populates="payments")


class AppSetting(Base):
    """Generic key-value store for runtime settings (e.g., current daily free prediction id)."""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

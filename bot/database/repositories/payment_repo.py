"""Payment repository."""
import random
from datetime import datetime, timedelta
from typing import Optional, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import Payment, PaymentStatus, PredictionTier


# how many seconds to wait before considering a payment expired
PAYMENT_TIMEOUT_MINUTES = 60


def _make_unique_amount(base_amount: float) -> float:
    """Add a tiny random fraction so we can match incoming tx by exact amount.

    The added amount is between 0.0001 and 0.0099 — less than 1 cent, so the
    user always sees the base price followed by a small unique tail.
    Examples for $12 base: 12.0007, 12.0042, 12.0091.
    """
    tail = random.randint(1, 99)  # 1..99 → adds 0.0001..0.0099
    return round(base_amount + tail / 10000, 4)


async def create_payment(
    session: AsyncSession,
    user_id: int,
    tier: PredictionTier,
    amount_usdt: float,
    wallet_address: str,
) -> Payment:
    expected = _make_unique_amount(amount_usdt)

    # ensure no collision with another awaiting payment
    while True:
        clash = await session.execute(
            select(Payment).where(
                Payment.expected_amount == expected,
                Payment.status == PaymentStatus.AWAITING,
            )
        )
        if clash.scalar_one_or_none() is None:
            break
        expected = _make_unique_amount(amount_usdt)

    payment = Payment(
        user_id=user_id,
        tier=tier,
        amount_usdt=amount_usdt,
        expected_amount=expected,
        wallet_address=wallet_address,
        expires_at=datetime.utcnow() + timedelta(minutes=PAYMENT_TIMEOUT_MINUTES),
    )
    session.add(payment)
    await session.commit()
    await session.refresh(payment)
    return payment


async def get_payment(session: AsyncSession, payment_id: int) -> Optional[Payment]:
    return await session.get(Payment, payment_id)


async def get_awaiting_payments(session: AsyncSession) -> List[Payment]:
    now = datetime.utcnow()
    result = await session.execute(
        select(Payment).where(
            Payment.status == PaymentStatus.AWAITING,
            Payment.expires_at > now,
        )
    )
    return list(result.scalars().all())


async def confirm_payment(
    session: AsyncSession, payment_id: int, tx_hash: str
) -> Optional[Payment]:
    payment = await session.get(Payment, payment_id)
    if payment and payment.status == PaymentStatus.AWAITING:
        payment.status = PaymentStatus.CONFIRMED
        payment.tx_hash = tx_hash
        payment.confirmed_at = datetime.utcnow()
        await session.commit()
        await session.refresh(payment)
        return payment
    return None


async def expire_old_payments(session: AsyncSession) -> int:
    now = datetime.utcnow()
    result = await session.execute(
        select(Payment).where(
            Payment.status == PaymentStatus.AWAITING,
            Payment.expires_at <= now,
        )
    )
    expired = list(result.scalars().all())
    for p in expired:
        p.status = PaymentStatus.EXPIRED
    if expired:
        await session.commit()
    return len(expired)


async def find_payment_by_amount(
    session: AsyncSession, amount: float
) -> Optional[Payment]:
    """Match an incoming transaction by its exact USDT amount."""
    result = await session.execute(
        select(Payment).where(
            Payment.expected_amount == amount,
            Payment.status == PaymentStatus.AWAITING,
        )
    )
    return result.scalar_one_or_none()


async def get_user_payments(
    session: AsyncSession, user_id: int, limit: int = 20
) -> List[Payment]:
    """Get user's payment history, newest first."""
    result = await session.execute(
        select(Payment)
        .where(Payment.user_id == user_id)
        .order_by(Payment.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())

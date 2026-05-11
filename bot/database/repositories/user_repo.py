"""User repository — CRUD operations on users."""
import secrets
import string
from typing import Optional

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import User, UserPrediction, Payment, PaymentStatus


def generate_referral_code(length: int = 8) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def get_user_by_telegram_id(session: AsyncSession, telegram_id: int) -> Optional[User]:
    result = await session.execute(
        select(User).where(User.telegram_id == telegram_id)
    )
    return result.scalar_one_or_none()


async def get_user_by_referral_code(session: AsyncSession, code: str) -> Optional[User]:
    result = await session.execute(
        select(User).where(User.referral_code == code)
    )
    return result.scalar_one_or_none()


async def create_user(
    session: AsyncSession,
    telegram_id: int,
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    language_code: Optional[str] = None,
    referrer_id: Optional[int] = None,
) -> User:
    # ensure unique referral code
    while True:
        code = generate_referral_code()
        existing = await get_user_by_referral_code(session, code)
        if existing is None:
            break

    user = User(
        telegram_id=telegram_id,
        username=username,
        first_name=first_name,
        language_code=language_code,
        referral_code=code,
        referrer_id=referrer_id,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def get_or_create_user(session: AsyncSession, telegram_id: int, **kwargs) -> tuple[User, bool]:
    user = await get_user_by_telegram_id(session, telegram_id)
    if user:
        return user, False
    user = await create_user(session, telegram_id, **kwargs)
    return user, True


async def set_terms_agreed(session: AsyncSession, user_id: int) -> None:
    user = await session.get(User, user_id)
    if user:
        user.agreed_to_terms = True
        await session.commit()


async def mark_free_trial_used(session: AsyncSession, user_id: int) -> None:
    user = await session.get(User, user_id)
    if user:
        user.used_free_trial = True
        await session.commit()


async def add_bonus_prediction(session: AsyncSession, user_id: int, count: int = 1) -> None:
    user = await session.get(User, user_id)
    if user:
        user.bonus_predictions += count
        await session.commit()


async def consume_bonus_prediction(session: AsyncSession, user_id: int) -> bool:
    user = await session.get(User, user_id)
    if user and user.bonus_predictions > 0:
        user.bonus_predictions -= 1
        await session.commit()
        return True
    return False


async def get_user_stats(session: AsyncSession, user_id: int) -> dict:
    """Aggregate stats for the user's personal cabinet."""
    total_predictions = await session.scalar(
        select(func.count(UserPrediction.id)).where(UserPrediction.user_id == user_id)
    )
    total_payments = await session.scalar(
        select(func.count(Payment.id)).where(
            Payment.user_id == user_id,
            Payment.status == PaymentStatus.CONFIRMED,
        )
    )
    total_spent = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount_usdt), 0)).where(
            Payment.user_id == user_id,
            Payment.status == PaymentStatus.CONFIRMED,
        )
    )
    referrals_count = await session.scalar(
        select(func.count(User.id)).where(User.referrer_id == user_id)
    )
    return {
        "total_predictions": total_predictions or 0,
        "total_payments": total_payments or 0,
        "total_spent_usdt": float(total_spent or 0),
        "referrals_count": referrals_count or 0,
    }


async def get_top_users(session: AsyncSession, limit: int = 10) -> list[tuple[User, int, float]]:
    """Top users by total spent."""
    result = await session.execute(
        select(
            User,
            func.count(Payment.id).label("payments_count"),
            func.coalesce(func.sum(Payment.amount_usdt), 0).label("total_spent"),
        )
        .outerjoin(Payment, (Payment.user_id == User.id) & (Payment.status == PaymentStatus.CONFIRMED))
        .group_by(User.id)
        .order_by(func.coalesce(func.sum(Payment.amount_usdt), 0).desc())
        .limit(limit)
    )
    return [(row[0], row[1], float(row[2])) for row in result.all()]


async def get_users_page(
    session: AsyncSession, page: int = 0, page_size: int = 5
) -> tuple[list[tuple[User, int, float, int]], int]:
    """Paginated users list with stats. Returns (rows, total_count).

    Each row: (user, payments_count, total_spent, predictions_count)
    """
    total = await session.scalar(select(func.count(User.id))) or 0

    result = await session.execute(
        select(
            User,
            func.count(Payment.id.distinct()).label("payments_count"),
            func.coalesce(func.sum(Payment.amount_usdt), 0).label("total_spent"),
        )
        .outerjoin(Payment, (Payment.user_id == User.id) & (Payment.status == PaymentStatus.CONFIRMED))
        .group_by(User.id)
        .order_by(User.created_at.desc())
        .offset(page * page_size)
        .limit(page_size)
    )
    rows: list[tuple[User, int, float, int]] = []
    from bot.database.models import UserPrediction
    for row in result.all():
        user, payments_count, total_spent = row
        pred_count = await session.scalar(
            select(func.count(UserPrediction.id)).where(UserPrediction.user_id == user.id)
        ) or 0
        rows.append((user, payments_count, float(total_spent), pred_count))
    return rows, total

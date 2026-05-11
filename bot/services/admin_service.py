"""Daily-free prediction storage + admin notification helpers."""
import logging
from typing import Optional

from aiogram import Bot
from sqlalchemy import select

from bot.config import settings
from bot.database import async_session
from bot.database.models import AppSetting, User


logger = logging.getLogger(__name__)


DAILY_FREE_KEY = "current_daily_free_prediction_id"


async def set_daily_free_prediction(prediction_id: int) -> None:
    async with async_session() as session:
        existing = await session.get(AppSetting, DAILY_FREE_KEY)
        if existing:
            existing.value = str(prediction_id)
        else:
            session.add(AppSetting(key=DAILY_FREE_KEY, value=str(prediction_id)))
        await session.commit()


async def get_daily_free_prediction_id() -> Optional[int]:
    async with async_session() as session:
        setting = await session.get(AppSetting, DAILY_FREE_KEY)
        if setting and setting.value:
            try:
                return int(setting.value)
            except ValueError:
                return None
    return None


async def clear_daily_free_prediction() -> None:
    async with async_session() as session:
        existing = await session.get(AppSetting, DAILY_FREE_KEY)
        if existing:
            await session.delete(existing)
            await session.commit()


async def notify_admins(bot: Bot, text: str) -> None:
    """Send a message to every admin currently in the database."""
    async with async_session() as session:
        result = await session.execute(
            select(User.telegram_id).where(User.is_admin.is_(True))
        )
        admin_ids = [row[0] for row in result.all()]

    # Also include hardcoded ADMIN_IDS in case they haven't pressed /start yet
    for tg_id in settings.ADMIN_IDS:
        if tg_id not in admin_ids:
            admin_ids.append(tg_id)

    for tg_id in admin_ids:
        try:
            await bot.send_message(tg_id, text, parse_mode="HTML")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to notify admin %s: %s", tg_id, exc)

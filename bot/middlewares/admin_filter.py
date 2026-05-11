"""Filter to restrict handlers to admin users."""
from aiogram.filters import BaseFilter
from aiogram.types import Message, CallbackQuery, TelegramObject

from bot.database import async_session
from bot.database.repositories import user_repo


class AdminOnly(BaseFilter):
    async def __call__(self, event: TelegramObject) -> bool:
        if isinstance(event, (Message, CallbackQuery)):
            tg_id = event.from_user.id if event.from_user else None
            if tg_id is None:
                return False
            async with async_session() as session:
                user = await user_repo.get_user_by_telegram_id(session, tg_id)
                return bool(user and user.is_admin)
        return False

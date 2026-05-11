"""Entry point for the Capper Bot."""
import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.config import settings
from bot.database import init_db, async_session
from bot.database.repositories import payment_repo
from bot.handlers import start, predictions, cabinet, admin, common, errors
from bot.services.payment_monitor import monitor as payment_monitor


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


async def expire_payments_job():
    """Mark old awaiting payments as EXPIRED."""
    async with async_session() as session:
        n = await payment_repo.expire_old_payments(session)
        if n:
            logger.info("Expired %d stale payments", n)


async def poll_payments_job():
    """Poll BSC for incoming USDT transfers."""
    try:
        confirmed = await payment_monitor.poll_once()
        if confirmed:
            logger.info("Confirmed %d new payment(s)", confirmed)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Payment monitor error: %s", exc)


async def main():
    if not settings.BOT_TOKEN:
        logger.error("BOT_TOKEN is not set. Copy .env.example to .env and configure it.")
        sys.exit(1)

    await init_db()
    logger.info("Database initialized.")

    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # Set bot commands so users see them in the Telegram UI
    from aiogram.types import BotCommand
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help", description="Справка"),
        BotCommand(command="cancel", description="Отменить текущее действие"),
    ])

    # Order matters: errors first, then admin, then common, then everything else.
    dp.include_router(errors.router)
    dp.include_router(common.router)
    dp.include_router(admin.router)
    dp.include_router(start.router)
    dp.include_router(predictions.router)
    dp.include_router(cabinet.router)

    await payment_monitor.initialize()

    scheduler = AsyncIOScheduler()
    scheduler.add_job(poll_payments_job, "interval", seconds=30, id="poll_payments")
    scheduler.add_job(expire_payments_job, "interval", minutes=5, id="expire_payments")
    scheduler.start()
    logger.info("Background scheduler started.")

    bot_info = await bot.get_me()
    logger.info("Bot started as @%s", bot_info.username)

    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
